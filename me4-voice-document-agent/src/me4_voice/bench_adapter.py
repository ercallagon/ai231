"""Swift behind the class RAG benchmark's four HTTP calls (me4-rag-bench docs/ADAPTER.md).

A thin adapter, not a second RAG engine:
- /ingest runs Swift's progressive ingest (native text, OCR, local BGE vectors) into one index per collection.
  A page's <id>.md is its text; its <id>.png is kept only as the original image (OCRed only when the markdown is
  empty), so a page is never indexed twice.
- /retrieve runs Swift's hybrid retrieval (BGE + FTS5 + heading fusion) and maps passages to distinct page ids.
- /answer gives a short answer verified by grounded.check: verbatim quotes, supported figures, named images.
  e2e searches the collection; gold reads only the supplied pages; web reads only the five supplied HTML files
  (no Tavily, no internet) as of query_time, and may say "invalid question" for a false premise.

usage: python -m me4_voice.bench_adapter --state DIR --tessdata DIR --bge-model DIR [--port 8000]
Set ME4_OPENROUTER_BASE=http://127.0.0.1:8790/v1 to meter every model call through crb's token proxy.
"""

import argparse
from contextlib import closing
import fcntl
from functools import lru_cache
from hashlib import sha256
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time

from . import calculation, cited as cited_answers, evidence_select, grounded, index, openrouter, progressive, structural_evidence, structural_search
from . import web_answer, web_evidence as saved_web, web_recovery
from .__main__ import VISUAL_QUESTION, retrieve_evidence

NAME = "swift-me4"
PAGE_CHARS = 8_000  # ViDoRe V3 page markdown: p90 5.2k, max 7.7k characters (hr sample)
CONTEXT_CHARS = 24_000  # about 6k tokens of text per answer
GOLD_CONTEXT_CHARS = 48_000  # gold mode: every supplied page is relevant; 24k dropped whole gold pages (BENCHMARK Round 11)
E2E_PAGES = 5
WIDE_PAGES = 40  # candidates for a triggered question; the 48k budget usually binds first (12-14 finance pages)
IMAGE_PAGES = 2  # original page images sent with a visual question, or a page whose markdown is nearly empty
THIN_MARKDOWN = 200
MAX_IMAGE_BYTES = 4_000_000
WEB_CHUNK = 1_500
WEB_CHUNKS = 8
WEB_ROW_CHARS = 6_000  # per page: dated table rows with their column header (ME4_WEB_TABLE_ROWS=0 turns them off)
ISO_DATE = re.compile(r"\b((?:19|20)\d\d)-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?\b")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
MAX_HTML = 3_000_000
SAFE = re.compile(r"[^A-Za-z0-9_.-]+")
INGEST_DEADLINE = 3_300  # seconds; crb waits 3,600 s for /ingest
PRICE_GUARD = "ME4_BENCH_BUDGET_USD"  # optional ceiling on this adapter's summed OpenRouter cost


def version():
    release = Path(__file__).resolve().parents[2] / "RELEASE"  # an installed Pi release has no .git
    if release.is_file():
        return release.read_text().strip()[:12] or "unknown"
    try:
        return subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=Path(__file__).parent,
                              capture_output=True, text=True, timeout=5).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return os.getenv("ME4_RELEASE", "unknown")


class Ledger:
    """Every model call's usage, appended to a JSONL ledger (default <state>/usage.jsonl).

    ME4_BENCH_LEDGER names one ledger shared by every adapter process, state folder and experiment, so
    ME4_BENCH_BUDGET_USD is a cumulative ceiling. The total is re-read from the file before each answer, and an
    answer is admitted only while spent + ME4_BENCH_CALL_RESERVE_USD (default $0.005, above one answer's two
    attempts) stays within the ceiling, so no call can carry the total past it.
    """

    def __init__(self, path):
        self.path, self.lock = Path(os.getenv("ME4_BENCH_LEDGER") or path), threading.Lock()

    @staticmethod
    def cost(entry):
        return sum(float(usage.get("cost") or 0) for usage in entry.get("usage") or [] if isinstance(usage, dict))

    @property
    def spent(self):
        if not self.path.exists():
            return 0.0
        total = 0.0
        for line in self.path.read_text().splitlines():
            try:
                total += self.cost(json.loads(line))
            except (ValueError, AttributeError, TypeError):
                continue
        return total

    def allowed(self):
        ceiling = os.getenv(PRICE_GUARD)
        if not ceiling:
            return True
        return self.spent + float(os.getenv("ME4_BENCH_CALL_RESERVE_USD") or 0.005) <= float(ceiling)

    def record(self, entry):
        import fcntl

        with self.lock, self.path.open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(json.dumps(entry | {"t": round(time.time(), 3)}) + "\n")


class Collections:
    """collection -> its own progressive index and source folder, recorded in <state>/collections.json."""

    def __init__(self, state, tessdata, model):
        self.state, self.tessdata, self.model = state, tessdata, model
        self.pointer = state / "collections.json"
        self.known = json.loads(self.pointer.read_text()) if self.pointer.exists() else {}
        self.lock, self.lock_known = threading.Lock(), threading.Lock()

    def ingest(self, collection, directory, deadline=None):
        deadline = deadline or float(os.getenv("ME4_BENCH_INGEST_DEADLINE_S") or INGEST_DEADLINE)
        root = Path(directory).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("dir is not a folder")
        name = SAFE.sub("_", collection)[:80] or "collection"
        db_path = self.state / f"{name}-{sha256(str(root).encode()).hexdigest()[:10]}.sqlite"
        pages = {path.stem for path in root.iterdir() if path.suffix.lower() == ".md"}

        def include(path):  # paired PNG: the markdown is the page's text; OCR only a page with no usable markdown
            if path.suffix.lower() != ".png":
                return True
            markdown = path.with_suffix(".md")
            return not markdown.exists() or not markdown.read_text(errors="replace").strip()

        pages |= {path.stem for path in root.iterdir() if path.suffix.lower() == ".png"}
        if not self.lock.acquire(timeout=deadline):
            raise ValueError("another ingest is still running")
        started, done, outcome = time.monotonic(), threading.Event(), {}

        def work():  # owns the lock until the ingest ends, even after the request has been answered
            try:
                outcome["report"] = progressive.ingest(db_path, root, self.tessdata, self.model, include=include)
            except Exception as error:  # noqa: BLE001  (reported to the waiting request, or logged)
                outcome["error"] = error
            finally:
                self.lock.release()
                done.set()

        self.pin(collection, db_path, root, "lexical")  # until this ingest reports, only committed text ranks
        threading.Thread(target=work, name=f"ingest-{name}", daemon=True).start()
        if not done.wait(deadline):
            # Near the harness limit: answer with the declared lexical configuration rather than lose the pack to a
            # timeout. The mode stays lexical for every question until the next /ingest of this collection, even
            # after the background vectors land, so the scored ranking never changes between questions.
            return {"ok": True, "pages": len(pages), "complete": False, "retrieval": "lexical",
                    "seconds": round(time.monotonic() - started, 1),
                    "note": "vectors still embedding; FTS5 ranking is fixed until the next /ingest"}
        if "error" in outcome:
            raise outcome["error"]
        report = outcome["report"]
        mode = "hybrid" if progressive.dense_ready(report) else "lexical"
        self.pin(collection, db_path, root, mode)
        return {"ok": True, "pages": len(pages), "complete": True, "retrieval": mode,
                "seconds": round(time.monotonic() - started, 1), "passages": report.get("passages"),
                "vectors": report.get("vectors"), "stage_seconds": report.get("stage_seconds")}

    def pin(self, collection, db_path, root, mode):
        """Record the collection's index and its fixed retrieval mode ('hybrid' or 'lexical')."""
        with self.lock_known:
            self.known[collection] = {"db": str(db_path), "dir": str(root), "retrieval": mode}
            self.pointer.write_text(json.dumps(self.known, indent=1))

    def get(self, collection):
        return self.known.get(collection)


def retrieval_model(entry, model):
    """The BGE model only for a collection pinned 'hybrid' (entries from before pinning were complete ingests)."""
    return model if entry.get("retrieval", "hybrid") == "hybrid" else None


def ranked_pages(entry, question, model, k, ledger=None):
    """Distinct page ids, best first, from Swift's ranking in the collection's pinned mode: hybrid only when the
    ingest reported every vector ready, otherwise FTS5 alone, never a mix that changes between questions. A question
    in another language than the pages is retrieved in theirs, as in Swift (crosslingual), within the ledger's budget."""
    with closing(sqlite3.connect(Path(entry["db"]).as_uri() + "?mode=ro", uri=True)) as db:
        evidence, index, _ = retrieve_evidence(db, question, retrieval_model(entry, model), limit=max(3 * k, 24),
                                               translate=ledger is None or ledger.allowed())
    if ledger is not None and (query := (index or {}).get("retrieval_query")):
        ledger.record({"mode": "retrieval_query", "language": query["language"], "error": query.get("error"),
                       "usage": [query["usage"]] if query.get("usage") else []})
    return list(dict.fromkeys(Path(row["path"]).stem for row in evidence))[:k]


def record_replies(body, mode, evidence, result):
    """Opt-in (ME4_BENCH_REPLIES=path, for development and held-out runs only): append the question, the evidence IDs
    and the parsed model replies, so a verification change can be re-checked offline without new model calls."""
    if not (target := os.getenv("ME4_BENCH_REPLIES")):
        return
    line = json.dumps({"t": round(time.time(), 3), "mode": mode, "collection": body.get("collection"),
                       "question": str(body.get("question") or ""), "query_time": body.get("query_time"),
                       "passages": list(evidence.passages), "images": list(evidence.images),
                       "replies": result.get("replies") or [], "status": result["status"],
                       "reason": result["reason"], "sources": result["sources"],
                       "evidence_chars": sum(len(row["text"]) for row in evidence.passages.values())}, ensure_ascii=False)
    with open(target, "a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(line + "\n")


def page_image(path):
    """Original page pixels for the model, re-encoded as JPEG only when the PNG is too large to send."""
    if not path or not Path(path).is_file():
        return None
    data = Path(path).read_bytes()
    if len(data) <= MAX_IMAGE_BYTES:
        return data
    try:
        from io import BytesIO

        from PIL import Image

        image = Image.open(BytesIO(data)).convert("RGB")
        image.thumbnail((2000, 2000))
        out = BytesIO()
        image.save(out, "JPEG", quality=85)
        return out.getvalue()
    except (ImportError, OSError, ValueError):
        return None


def chart_rows(page_id):
    """Opt-in challenger (ME4_CHART_ROWS_DIR): label-value rows already read from a chart page's layout, appended as
    table lines so each value is cited with its category and series. A row exists only where the value text matched
    the page's own text, its column and its bar colour's legend entry were unambiguous (2026-12-03)."""
    if not structural_evidence.PAGE_ID.fullmatch(page_id) or not (folder := os.getenv("ME4_CHART_ROWS_DIR")):
        return ""
    path = Path(folder) / f"{page_id}.json"
    try:
        record = json.loads(path.read_text())
        rows = record.get("rows") if isinstance(record, dict) else None
    except (OSError, ValueError):
        return ""
    if not isinstance(rows, list):
        return ""
    lines = ["| " + " | ".join(row) + " |" for row in rows
             if isinstance(row, list) and len(row) == 3
             and all(isinstance(x, str) and x.isprintable() and "|" not in x for x in row)]
    return ("Chart values read from the figure layout (category | series | value):\n" + "\n".join(lines)) if lines else ""


@lru_cache(maxsize=64)
def document_aliases(root, document):
    return structural_search.country_aliases(Path(root), {document}).get(document, {})


def page_aliases(root, page_id):
    """Country codes printed with their names elsewhere in the same document (unambiguous pairs only)."""
    try:
        return document_aliases(str(root), structural_search.document(page_id))
    except OSError:
        return {}


def page_evidence(question, pages, budget=CONTEXT_CHARS, *, structural_hits=()):
    """pages: [(page_id, markdown, image_path)] in rank order -> grounded.Evidence within the context budget."""
    passages, images, page_rows = [], {}, []
    structure_budget = structural_evidence.MAX_EXTRA_CHARS
    select = structural_evidence.selecting()
    wants_pixels = bool(VISUAL_QUESTION.search(question))
    for rank, (page_id, markdown, image_path) in enumerate(pages):
        text = (markdown or "").strip()[:min(PAGE_CHARS, budget)]
        if text and (rows := chart_rows(page_id)):
            text = (text + "\n" + rows)[:min(PAGE_CHARS + len(rows) + 1, budget)]
        if text:
            budget -= len(text)
            if structure_budget and not select:
                rows = structural_evidence.rows_for_page(page_id, markdown or "", image_path)
                enriched = structural_evidence.append_rows(text, rows, structure_budget)
                structure_budget -= len(enriched) - len(text)
            else:
                enriched = text
                if select and (rows := structural_evidence.rows_for_page(page_id, markdown or "", image_path)):
                    page_rows.append((page_id, rows))
            passages.append({"id": page_id, "label": f"page {page_id}", "text": enriched})
        if rank < IMAGE_PAGES and (wants_pixels or len(text) < THIN_MARKDOWN):
            if pixels := page_image(image_path):
                images[f"image:{page_id}"] = ({"label": f"original image of page {page_id}"}, pixels)
        if budget <= 0:
            break
    if page_rows:  # question-relevant structural rows across the packed pages, appended to their own page
        roots = {page_id: Path(image_path).parent for page_id, _, image_path in pages if image_path}
        aliases = {page: page_aliases(roots[page], page) for page, _ in page_rows if page in roots}
        chosen = structural_evidence.select_rows(question, page_rows, structure_budget, aliases,
                                                 index.question_tokens(question))
        for passage in passages:
            if rows := chosen.get(passage["id"]):
                enriched = structural_evidence.append_rows(passage["text"], rows, structure_budget)
                structure_budget -= len(enriched) - len(passage["text"])
                passage["text"] = enriched
    evidence = grounded.Evidence(passages, images)
    structural_search.append_parents(evidence, structural_hits, structure_budget)
    return evidence


class PageText(HTMLParser):
    """Visible text of one HTML page, with block breaks and table cells kept apart."""

    SKIP = {"script", "style", "noscript", "template", "svg", "head"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article",
             "header", "footer", "ul", "ol", "dd", "dt", "blockquote", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip, self.title, self.in_title = [], 0, "", False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)

    def text(self):
        lines = (" ".join(line.split()) for line in "".join(self.parts).splitlines())
        return "\n".join(line for line in lines if line)


def html_text(path):
    raw = Path(path).read_bytes()[:MAX_HTML].decode("utf-8", "replace")
    parser = PageText()
    try:
        parser.feed(raw)
        parser.close()
    except (AssertionError, ValueError):
        pass
    return parser.text()


def dated_rows(question, pages):
    """Saved-page table rows printed with the question's ISO date ("2021-12" -> rows dated "December ..."), each under
    its column header, in page order. Game logs and schedules split one month across several 1,500-character
    chunks, so lexical chunk ranking packs few or none of them. Only pages whose title, name or URL carries the
    year are read, and the rows are evidence like any other passage: the answer is verified against them as usual."""
    if os.getenv("ME4_WEB_TABLE_ROWS") == "0":
        return []
    dates = ISO_DATE.findall(question)
    if not dates:
        return []
    passages = []
    for number, page in enumerate(pages):
        about = " ".join(str(page.get(key) or "") for key in ("page_name", "page_url"))
        wanted = [(MONTHS[int(month) - 1], day) for year, month, day in dates if year in about]
        if not wanted or not page.get("path"):
            continue
        pattern = re.compile("|".join(rf"\b(?:{name}|{name[:3]}\.?)\s+{int(day)}\b" if day else
                                      rf"\b(?:{name}|{name[:3]}\.?)\s+\d{{1,2}}\b" for name, day in wanted))
        try:
            title, blocks = saved_web.extract(page["path"])
        except (OSError, saved_web.etree.LxmlError, ValueError):
            continue
        lines, header, size = [], "", 0
        for block in blocks:
            if block.startswith("Columns "):
                header = block[len("Columns "):]
            elif block.startswith("| ") and pattern.search(block):
                add = ([header] if header and header not in lines else []) + [block]
                if size + sum(len(line) + 1 for line in add) > WEB_ROW_CHARS:
                    break
                lines += add
                size += sum(len(line) + 1 for line in add)
        if lines:
            label = " · ".join(str(page.get(key)) for key in ("page_name", "page_url", "page_last_modified")
                               if page.get(key))
            passages.append({"id": f"W{number}-rows", "path": str(page["path"]), "label": f"{label} · dated table rows",
                             "locator": page.get("page_name") or "", "text": "\n".join(lines)})
    return passages


def web_evidence(question, pages):
    """The best passages of the supplied pages, ranked by Swift's lexical retrieval in a throwaway index."""
    chunks = []
    for number, page in enumerate(pages):
        path = page.get("path")
        try:
            text = html_text(path) if path else ""
        except OSError:
            text = ""
        text = text or page.get("page_snippet") or ""
        label = " · ".join(str(page.get(key)) for key in ("page_name", "page_url", "page_last_modified")
                           if page.get(key))
        for offset in range(0, len(text), WEB_CHUNK):
            chunks.append({"id": f"W{number}-{offset // WEB_CHUNK}", "path": str(path or number), "label": label,
                           "locator": page.get("page_name") or "", "text": text[offset:offset + WEB_CHUNK]})
    if not chunks:
        return grounded.Evidence()
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(index.EVIDENCE_SCHEMA)
        db.executemany("INSERT INTO evidence (id, path, locator, digest, text) VALUES (?, ?, ?, '', ?)",
                       ((c["id"], c["path"], c["locator"], c["text"]) for c in chunks))
        hits = [row["id"] for row in index.retrieve(db, question, WEB_CHUNKS)]
    by_id = {c["id"]: c for c in chunks}
    if len(hits) < WEB_CHUNKS:  # too few matching words: the top of each page fills the rest
        hits += [c["id"] for c in chunks if c["id"].endswith("-0") and c["id"] not in hits][:WEB_CHUNKS - len(hits)]
    return grounded.Evidence([by_id[identity] for identity in hits] + dated_rows(question, pages))


class Adapter:
    def __init__(self, state, tessdata, model):
        state.mkdir(parents=True, exist_ok=True)
        self.collections = Collections(state, tessdata, model)
        self.model = model
        self.ledger = Ledger(state / "usage.jsonl")
        self.version = version()
        self.structural_search = structural_search.Search()

    def retrieve(self, body):
        entry = self.collections.get(body.get("collection"))
        if entry is None:
            return {"pages": [], "note": "collection not ingested"}
        k = max(1, min(int(body.get("k") or 10), 100))
        return {"pages": ranked_pages(entry, str(body.get("question") or ""), self.model, k, self.ledger)}

    def ingest(self, body):
        collection = str(body.get("collection") or "")
        old = self.collections.get(collection)
        result = self.collections.ingest(collection, body.get("dir") or body.get("directory") or "")
        current = self.collections.get(collection)
        for root in {entry["dir"] for entry in (old, current) if entry}:
            self.structural_search.reset(root)
        return result

    def answer(self, body):
        question, mode = str(body.get("question") or ""), body.get("mode") or "e2e"
        context = ""
        structured_web = mode == "web" and os.getenv("ME4_STRUCTURED_CRAG") == "1"
        if mode == "gold":
            pages = [(str(c.get("page_id")), c.get("markdown") or "", c.get("image_path"))
                     for c in body.get("context") or []]
            evidence = page_evidence(question, pages, GOLD_CONTEXT_CHARS)
        elif mode == "web":
            pack_web = saved_web.pack if structured_web else web_evidence
            evidence = pack_web(question, body.get("pages") or [])
            if body.get("query_time"):
                context = (f"The question was asked at {body['query_time']}. Answer as of that time; prefer the "
                           "most recent page that applies to it.")
        else:
            entry = self.collections.get(body.get("collection"))
            if entry is None:
                return {"answer": "I don't know", "cited": [], "status": "abstained", "reason": "not_ingested"}
            root = Path(entry["dir"])

            def text(page_id):
                path = root / f"{page_id}.md"
                return path.read_text(errors="replace") if path.is_file() else ""
            wide = evidence_select.triggered(question) or (calculation.enabled() and evidence_select.needs_context(question))
            if wide:
                # Multi-part and list questions: the hybrid ranking packed to the gold budget instead of five pages.
                # Same required-fact reach as V2 selection on the audited ten (18/24), with no selection call.
                ids, budget = ranked_pages(entry, question, self.model, WIDE_PAGES, self.ledger), GOLD_CONTEXT_CHARS
            else:
                ids, budget = ranked_pages(entry, question, self.model, E2E_PAGES, self.ledger), CONTEXT_CHARS
            pages = [(page_id, text(page_id), root / f"{page_id}.png") for page_id in ids]
            hits = self.structural_search.hits(root, question)
            evidence = page_evidence(question, pages, budget, structural_hits=hits)
        if not evidence.passages and not evidence.images:
            return {"answer": "I don't know", "cited": [], "status": "abstained", "reason": "no_evidence"}
        if not self.ledger.allowed():
            return {"answer": "I don't know", "cited": [], "status": "abstained", "reason": "budget_reached"}
        try:
            # Document questions: a complete answer written over numbered text units, released sentence by sentence
            # only where its own citations support it. Web (CRAG) facts and visual questions keep the verified short
            # phrase and its original-pixel path.
            textual = mode != "web" and evidence.passages and not VISUAL_QUESTION.search(question)
            if structured_web:
                result = web_answer.answer(question, evidence, context, grounded.asked_date(body.get("query_time")))
            elif textual:
                result = cited_answers.answer(question, evidence, context=context)
                if (mode == "e2e" and not wide and result["reason"] == "insufficient_evidence"
                        and os.getenv("ME4_ABSTAIN_WIDEN", "1") == "1" and self.ledger.allowed()):
                    # The five-page lookup found nothing: one retry over the same hybrid ranking packed to the
                    # wide budget, as triggered questions already are. Released answers never take this path.
                    ids = ranked_pages(entry, question, self.model, WIDE_PAGES, self.ledger)
                    wider = page_evidence(question, [(i, text(i), root / f"{i}.png") for i in ids], GOLD_CONTEXT_CHARS,
                                          structural_hits=hits)
                    if set(wider.passages) - set(evidence.passages):
                        retry = cited_answers.answer(question, wider, context=context)
                        retry["usage"] = list(result.get("usage") or []) + list(retry.get("usage") or [])
                        result, evidence = retry, wider
            else:
                asked = grounded.asked_date(body.get("query_time")) if mode == "web" else None
                result = grounded.answer(question, evidence, context=context, premise=mode == "web", asked=asked)
                if mode == "web" and web_recovery.enabled() and self.ledger.allowed():
                    result, evidence = web_recovery.recover(question, body.get("pages") or [], evidence,
                                                            result, context, asked)
        except (RuntimeError, ValueError) as error:
            self.ledger.record({"mode": mode, "error": str(error)[:200]})
            return {"answer": "I don't know", "cited": [], "status": "abstained", "reason": "provider_error"}
        self.ledger.record({"mode": mode, "status": result["status"], "reason": result["reason"],
                            "rejections": result.get("rejections") or [], "usage": result["usage"]})
        record_replies(body, mode, evidence, result)
        cited = [] if mode == "web" else list(dict.fromkeys(
            source["id"].removeprefix("image:") for source in result["sources"]))
        return {"answer": result["answer"], "cited": cited, "status": result["status"], "reason": result["reason"]}


def handler(adapter):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # questions and paths stay out of the console
            pass

        def reply(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.split("?")[0] == "/health":
                modes = {name: entry.get("retrieval", "hybrid") for name, entry in adapter.collections.known.items()}
                return self.reply(200, {"ok": True, "name": NAME, "version": adapter.version,
                                        "model": openrouter.MODEL, "answer_model": openrouter.answer_model()[0],
                                        "retrieval": modes})
            self.reply(404, {"error": "not found"})

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}") if length <= 50_000_000 else None
                if not isinstance(body, dict):
                    return self.reply(400, {"error": "a JSON object is required"})
                route = self.path.split("?")[0]
                if route == "/ingest":
                    return self.reply(200, adapter.ingest(body))
                if route == "/retrieve":
                    return self.reply(200, adapter.retrieve(body))
                if route == "/answer":
                    return self.stream(adapter.answer(body))
                self.reply(404, {"error": "not found"})
            except (OSError, ValueError, sqlite3.Error) as error:
                self.reply(400 if isinstance(error, (ValueError, FileNotFoundError)) else 500,
                           {"error": type(error).__name__, "detail": str(error)[:200]})

        def stream(self, result):
            """Server-sent events. The answer is released only after it was verified, as one delta."""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            for event in ({"delta": result["answer"]}, {"done": True, "cited": result["cited"],
                                                         "status": result["status"], "reason": result["reason"]}):
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
            self.close_connection = True

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", type=Path, required=True, help="folder for the per-collection indexes and usage")
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--bge-model", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    openrouter.endpoint()  # an invalid ME4_OPENROUTER_BASE fails at start, not on the first question
    adapter = Adapter(args.state.resolve(), args.tessdata, args.bge_model)
    server = ThreadingHTTPServer((args.host, args.port), handler(adapter))
    server.daemon_threads = True
    print(f"{NAME} {adapter.version} adapter on http://{args.host}:{args.port} "
          f"(model calls via {openrouter.endpoint().rsplit('/chat/', 1)[0]})", flush=True)
    with server:
        try:
            server.serve_forever()
        finally:
            adapter.structural_search.reset()


if __name__ == "__main__":
    main()
