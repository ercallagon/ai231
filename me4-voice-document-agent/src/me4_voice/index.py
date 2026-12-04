"""Local text extraction, indexing and original source checks."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import sqlite3
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
import csv

from . import tables


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}  # text comes from the progressive OCR stage
SUFFIXES = {".txt", ".md", ".pdf", ".pptx", ".docx", ".csv", ".xlsx", *IMAGE_SUFFIXES}
MAX_IMAGE_PIXELS = 50_000_000
STOP_WORDS = set("a an and are as at be by can did do does for from how i in is it "
                 "of on or should that the to was were what when where which who with".split())
# What one retrieved passage hands to the answer model. Prose pages run to about 5,000-9,000 characters, and answers
# past 3,000 were lost (2026-12-04: 2/6 such questions answered at 3,000, 5/6 at 6,000, input tokens +22%). Table row
# groups stay shorter: exact table questions read the stored rows instead.
MAX_EXCERPT = 6_000
MAX_TABLE_EXCERPT = 3_000
EVIDENCE_SCHEMA = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS evidence USING "
    "fts5(id UNINDEXED, path UNINDEXED, locator UNINDEXED, digest UNINDEXED, text)"
)


def index_root(root):
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Ingest expects a folder.")
    return root


def input_files(root):
    for path in sorted(root.rglob("*")):
        if (path.suffix.lower() in SUFFIXES and not path.is_symlink() and path.is_file()
                and not any(part.startswith((".", "~$")) or part == "__MACOSX"
                            for part in path.relative_to(root).parts)):
            yield path


def evidence_id(root, path, digest, locator):
    label = f"{path.relative_to(root)}\0{digest}\0{locator}"
    return "E-" + sha256(label.encode()).hexdigest()[:16]


def table_exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def text_chunks(text, markdown):
    headings = []
    block = []
    start = 1
    for number, line in enumerate([*text.splitlines(), ""], 1):
        heading = re.fullmatch(r"(#{1,6})\s+(.+)", line.strip()) if markdown else None
        if (heading or not line.strip()) and block:
            span = f"lines {start}–{number - 1}"
            section = " / ".join(title for _, title in headings)
            yield f"{section} ({span})" if section else span, "\n".join(block)
            block.clear()
        if heading:
            depth = len(heading[1])
            headings = [(level, title) for level, title in headings if level < depth]
            headings.append((depth, heading[2]))
        elif line.strip():
            if not block:
                start = number
            block.append(line)


def pdf_chunks(data):
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as document:
        for page in document:
            if text := page.get_text().strip():
                yield f"page {page.number + 1}", text


def chart_lines(chart):
    """A native PPTX chart's own data as text: title, then one line per series pairing each category with its value.
    Overnight 2026-12-04 (D15): a column chart's values lived only in the chart part, so "which region scored lowest"
    found a slide holding just its title and abstained."""
    try:
        title = chart.chart_title.text_frame.text.strip() if chart.has_title else ""
        lines = [f"Chart: {title}"] if title else []
        for plot in chart.plots:
            categories = [str(c) for c in plot.categories]
            for series in plot.series:
                pairs = [f"{c}: {v:g}" for c, v in zip(categories, series.values) if v is not None]
                if pairs:
                    lines.append(f"{series.name or 'Series'} — " + "; ".join(pairs))
        return lines
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return []  # an unusual chart part keeps the slide's other text


def slide_chunks(data):
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    def shape_text(shapes):
        for shape in shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from shape_text(shape.shapes)
            if shape.has_text_frame and shape.text.strip():
                yield shape.text.strip()
            if shape.has_table:
                for row in shape.table.rows:
                    yield " | ".join(cell.text for cell in row.cells)
            if getattr(shape, "has_chart", False):
                yield from chart_lines(shape.chart)

    for number, slide in enumerate(Presentation(BytesIO(data)).slides, 1):
        if body := "\n".join(shape_text(slide.shapes)):
            yield f"slide {number}", body
        if slide.has_notes_slide:
            frame = slide.notes_slide.notes_text_frame
            if frame is not None and (notes := frame.text.strip()):
                yield f"slide {number} notes", notes


def extract(path, data, tables_out=None):
    """Passages as (locator, text). CSV and XLSX tables are also appended to tables_out for calculations."""
    suffix = path.suffix.lower()
    if suffix in {".csv", ".xlsx"}:
        from .tables import file_tables, passages

        found = file_tables(path, data)
        if tables_out is not None:
            tables_out.extend(found)
        yield from passages(found)
    elif suffix == ".docx":
        from .ooxml import docx_chunks

        yield from docx_chunks(data)
    elif suffix == ".pdf":
        yield from pdf_chunks(data)
    elif suffix == ".pptx":
        yield from slide_chunks(data)
    elif suffix in IMAGE_SUFFIXES:
        image_size(data)  # validate now; OCR adds the text later
    else:
        yield from text_chunks(data.decode("utf-8-sig"), suffix == ".md")


def image_size(data):
    """(width, height) from a PNG or JPEG header, without decoding pixels; rejects malformed or huge images."""
    size = None
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        size = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    elif data[:3] == b"\xff\xd8\xff":
        at = 2
        while at + 9 < len(data) and data[at] == 0xFF:
            marker, length = data[at + 1], int.from_bytes(data[at + 2:at + 4], "big")
            if 0xC0 <= marker <= 0xCF and marker not in {0xC4, 0xC8, 0xCC}:
                size = int.from_bytes(data[at + 7:at + 9], "big"), int.from_bytes(data[at + 5:at + 7], "big")
                break
            at += 2 + length
    if not size or not all(size):
        raise ValueError("not a readable PNG or JPEG image")
    if size[0] * size[1] > MAX_IMAGE_PIXELS:
        raise ValueError("image larger than 50 megapixels")
    return size


def ingest(db, root):
    from pptx.exc import PackageNotFoundError

    root = index_root(root)
    db.execute(EVIDENCE_SCHEMA)
    indexed = passages = 0
    skipped = []
    with db:
        if table_exists(db, "progressive_config"):
            raise ValueError("Use ingest --progressive to update this database.")
        db.execute("DELETE FROM evidence")
        tables.forget(db)
        for path in input_files(root):
            relative = path.relative_to(root)
            try:
                data = path.read_bytes()
                digest = sha256(data).hexdigest()
                found = []
                chunks = list(extract(path, data, found))
            except (OSError, ValueError, RuntimeError, BadZipFile, PackageNotFoundError, ParseError,
                    UnicodeDecodeError, csv.Error, KeyError) as error:
                skipped.append({"path": str(relative), "reason": type(error).__name__})
                continue
            if not chunks:
                skipped.append({"path": str(relative), "reason": "no extractable text"})
                continue
            for locator, body in chunks:
                db.execute("INSERT INTO evidence VALUES (?, ?, ?, ?, ?)",
                           (evidence_id(root, path, digest, locator), str(path), locator, digest, body))
                passages += 1
            tables.store(db, path, digest, found, lambda locator: evidence_id(root, path, digest, locator))
            indexed += 1
        if not passages:
            raise ValueError("No supported documents with extractable text; the index was not replaced.")
    return {"files_indexed": indexed, "passages": passages, "skipped": skipped}


def excerpt(row):
    tabular = "path" in row.keys() and str(row["path"]).casefold().endswith((".csv", ".tsv", ".xlsx"))
    return {key: row[key] for key in row.keys() if key != "deck_context"} | {
        "text": " ".join(row["text"].split())[:MAX_TABLE_EXCERPT if tabular else MAX_EXCERPT]}


HEADING_SELECTIVE = 30  # a word in more section headings than this (a manual's own title, "page") is not a cue
HEADING_POSITION = re.compile(r"\s*\([^)]*\)\s*$")  # "(lines 9–9)": where the passage is, not its title


def heading_matches(db, tokens, limit=6):
    """Up to `limit` (six) passages whose section heading has the most selective asked words.

    Headings are stored as unindexed locators, so this is one plain LIKE scan to count how selective each word is,
    one more for the few candidates, and whole-word scoring of those candidates in Python.
    """
    probes = [token for token in tokens if len(token) >= 3 and token.isalpha() and token.isascii()][:8]
    if not probes:
        return []
    likes = [f"%{token}%" for token in probes]  # letters only, so no LIKE wildcards in a token
    # A progressive index keeps locators in a small side table; scanning evidence would read every passage's text.
    columns = {row[1] for row in db.execute("PRAGMA table_info(progressive_passages)")}
    side = "locator" in columns
    # Spreadsheet row groups ("rows 2-11") are never section headings: skip them when the index flags them.
    source = ("(SELECT locator FROM progressive_passages WHERE embed)" if "embed" in columns
              else "progressive_passages" if side else "evidence")
    counts = db.execute(f"SELECT {', '.join('coalesce(sum(locator LIKE ?), 0)' for _ in probes)} FROM {source}",
                        likes).fetchone()
    selective = [token for token, count in zip(probes, counts) if 0 < count <= HEADING_SELECTIVE]
    if not selective:
        return []
    where = " OR ".join("locator LIKE ?" for _ in selective)
    flag = " AND embed" if "embed" in columns else ""
    rows = db.execute(f"SELECT rowid, * FROM evidence WHERE rowid IN (SELECT fts FROM progressive_passages "
                      f"WHERE ({where}){flag})"
                      if side else f"SELECT rowid, * FROM evidence WHERE {where}",
                      [f"%{token}%" for token in selective]).fetchall()
    wanted = set(selective)

    def score(row):
        title = HEADING_POSITION.sub("", row["locator"] or "").casefold()
        return len(wanted & set(re.findall(r"[^\W_]+", title)))

    ranked = sorted((row for row in rows if score(row)), key=lambda row: (-score(row), row["rowid"]))[:limit]
    return [{key: row[key] for key in row.keys() if key not in {"rowid", "deck_context"}} for row in ranked]


COMMON_SHARE = 0.05  # a word in more than 5% of passages adds little to bm25 but dominates its cost
# passages. Held-out ViDoRe V3 packs (2.2k-2.9k pages, 2026-11-28): pruning words in >5% of passages dropped topical
# words and cost up to 9.6 nDCG@10 (finance 41.3 -> 50.9 unpruned) for 10 ms; only large indexes need the saving.
PRUNE_FROM = 20_000


def selective_tokens(db, tokens):
    """Drop words that occur in more than COMMON_SHARE of passages from the OR query (all are kept when every word
    is that common). Laptop, 1,553-file index with 71k passages: bm25 over words such as "73" (10,726 passages) cost
    217 ms per question; the pruned query and its vocabulary lookup cost 15 ms."""
    if len(tokens) < 2:
        return tokens
    try:
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.evidence_vocab USING fts5vocab(main, 'evidence', 'row')")
        passages = db.execute("SELECT count(*) FROM progressive_passages").fetchone()[0] if db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='progressive_passages'").fetchone() else None
        if not passages or passages < PRUNE_FROM:
            return tokens  # a small index is cheap to score whole; ranking is left exactly as it was
        frequency = dict(db.execute(f"SELECT term, doc FROM temp.evidence_vocab WHERE term IN "
                                    f"({','.join('?' * len(tokens))})", tokens))
    except sqlite3.OperationalError:
        return tokens
    rare = [token for token in tokens if frequency.get(token, 0) <= COMMON_SHARE * passages]
    return rare if any(frequency.get(token, 0) for token in rare) else tokens  # never only unmatched words


def question_tokens(question):
    """The asked words, in order, without stop words (at most 32)."""
    return list(dict.fromkeys(
        token for token in re.findall(r"[^\W_]+", question.casefold()) if token not in STOP_WORDS
    ))[:32]


def lexical_scored(db, tokens, limit, *, path=None):
    """[(passage excerpt, bm25 relevance)] best first for the OR query over the selective asked words."""
    query = " OR ".join(f'"{token}"' for token in selective_tokens(db, tokens))
    scope, params = (" AND path=?", (path,)) if path is not None else ("", ())
    rows = db.execute("SELECT *, bm25(evidence) AS relevance FROM evidence WHERE evidence MATCH ?" + scope +
                      " ORDER BY relevance, rowid LIMIT ?", (query, *params, limit)).fetchall()
    return [(excerpt({key: row[key] for key in row.keys() if key != "relevance"}), -row["relevance"]) for row in rows]


def fuse_headings(rows, headed, limit):
    """Reciprocal-rank fusion of a ranking with heading matches: a section titled with the asked words is found even
    when its own text lacks them. Live 2026-11-24: "pump manual safety" missed "## Safety / Isolate the supply before
    opening the casing." because headings are stored as unindexed locators."""
    scores, best, by_id = {}, {}, {}
    for ranking in (rows, headed):
        for rank, row in enumerate(ranking, 1):
            by_id.setdefault(row["id"], row)
            scores[row["id"]] = scores.get(row["id"], 0) + 1 / (60 + rank)
            best[row["id"]] = min(best.get(row["id"], rank), rank)
    ranked = sorted(scores, key=lambda key: (-scores[key], best[key]))  # stable: the ranking first on ties
    return [excerpt(by_id[key]) for key in ranked[:limit]]


def retrieve(db, question, limit=6):
    tokens = question_tokens(question)
    if not tokens:
        return []
    db.row_factory = sqlite3.Row
    try:
        rows = [row for row, _ in lexical_scored(db, tokens, limit)]
        headed = heading_matches(db, tokens, limit)
        return fuse_headings(rows, headed, limit) if headed else rows
    except sqlite3.OperationalError as error:
        if "no such table: evidence" in str(error):
            raise ValueError("No document index. Run ingest first.") from None
        raise


def source_current(row):
    path = Path(row["path"])
    try:
        return path.resolve(strict=True) == path and sha256(path.read_bytes()).hexdigest() == row["digest"]
    except OSError:
        return False
