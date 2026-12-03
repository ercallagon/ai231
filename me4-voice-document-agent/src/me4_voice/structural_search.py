"""Optional FTS5 discovery of citable raster rows by original page."""

from collections import OrderedDict, defaultdict
import os
from pathlib import Path
import re
import sqlite3
import threading

from . import index, structural_evidence

MAX_PARENT_PAGES = 3
MAX_PAGE_CHARS = 3000
MAX_SIDECARS = 2500
MAX_INDEX_TEXT_BYTES = 8 * 1024 * 1024
MAX_CACHED_COLLECTIONS = 2
CODE = re.compile(r"[A-Z]{2}")
NAME = re.compile(r"[A-Z][a-z]+(?:[ -][A-Za-z]+){0,4}")
PAGE_SUFFIX = re.compile(r"__p\d+$")
COUNTRY_LEGEND = re.compile(
    r"\bcountry\s+(?:abbreviations?|codes?)\b|^codes\s*$|\|\s*country\s*\|\s*country\s*\|",
    re.I | re.M,
)
YEAR = re.compile(r"\b(?:19|20)\d\d\b")
PERIOD = re.compile(r"[|;]\s*((?:19|20)\d\d)\s*[:/|]")


def document(page):
    return PAGE_SUFFIX.sub("", page)


def country_aliases(root, documents):
    """Use only unambiguous code/name columns printed in the same document."""
    aliases = defaultdict(lambda: defaultdict(set))
    for path in root.glob("*.md"):
        identity = document(path.stem)
        if identity not in documents or identity == path.stem:
            continue
        markdown = path.read_text(encoding="utf-8", errors="replace")
        if not COUNTRY_LEGEND.search(markdown):
            continue
        for line in markdown.splitlines():
            if not line.startswith("|"):
                continue
            fields = [field.strip() for field in line.strip().strip("|").split("|")]
            paired = [
                (code, name)
                for code, name in zip(fields[::2], fields[1::2])
                if code or name
            ]
            if len(fields) % 2 or not all(
                CODE.fullmatch(code) and NAME.fullmatch(name) for code, name in paired
            ):
                continue
            for code, name in paired:
                aliases[identity][code].add(name)
    return {
        doc: {
            code: next(iter(names)) for code, names in codes.items() if len(names) == 1
        }
        for doc, codes in aliases.items()
    }


def current_rows(root, folder, page):
    markdown = root / f"{page}.md"
    try:
        text = markdown.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ()
    return (
        structural_evidence.cached_page(
            folder / f"{page}.json", page, text, markdown.with_suffix(".png")
        )
        or ()
    )


def build(db, root, folder):
    db.execute(
        "CREATE VIRTUAL TABLE structural USING fts5(page UNINDEXED, row_text, alias, tokenize='porter unicode61')"
    )
    paths = sorted(
        path
        for path in folder.glob("*.json")
        if structural_evidence.PAGE_ID.fullmatch(path.stem)
    )
    if len(paths) > MAX_SIDECARS:
        raise ValueError("structural sidecar count exceeds development index limit")
    pages = {}
    text_bytes = 0
    for path in paths:
        if rows := current_rows(root, folder, path.stem):
            text_bytes += sum(len(row.encode()) for row in rows)
            if text_bytes > MAX_INDEX_TEXT_BYTES:
                raise ValueError("structural row text exceeds development index limit")
            pages[path.stem] = rows
    aliases = country_aliases(root, {document(page) for page in pages})
    for page, rows in pages.items():
        names = aliases.get(document(page), {})
        for row in rows:
            fields = [field.strip() for field in row.strip("|").split("|")]
            label = (
                fields[1]
                if fields[0].lower().startswith("table ") and len(fields) > 1
                else fields[0]
            )
            db.execute(
                "INSERT INTO structural VALUES (?, ?, ?)",
                (page, row, names.get(label, "")),
            )


def rank(db, question):
    """Rank parents by their best matching row, with a minimum lexical witness."""
    tokens = index.question_tokens(question)
    terms = [term for term in tokens if term.isalpha() and len(term) >= 3]
    years = {term for term in tokens if YEAR.fullmatch(term)}
    if not terms:
        return []
    matches = defaultdict(set)
    for term in terms:
        for (rowid,) in db.execute(
            "SELECT rowid FROM structural WHERE structural MATCH ?", (f'"{term}"',)
        ):
            matches[rowid].add(term)
    query = " OR ".join(f'"{term}"' for term in terms)
    candidates = {}
    for rowid, page, row, alias, score in db.execute(
        "SELECT rowid, page, row_text, alias, -bm25(structural) FROM structural "
        "WHERE structural MATCH ? ORDER BY 5 DESC, rowid",
        (query,),
    ):
        best, rows, entities, periods, supported = candidates.setdefault(
            page, (score, [], set(), set(), False)
        )
        rows.append(row)
        if alias and set(alias.lower().split()) <= set(terms):
            entities.add(alias)
        periods.update(years.intersection(PERIOD.findall(row)))
        candidates[page] = (
            best,
            rows,
            entities,
            periods,
            supported or len(matches[rowid]) >= 2,
        )
    eligible = [
        (page, score, rows)
        for page, (score, rows, entities, periods, supported) in candidates.items()
        if supported or (len(entities) >= 2 and len(periods) >= 2)
    ]
    if not eligible:
        return []
    best = eligible[0][1]
    return [(page, rows) for page, score, rows in eligible if score >= best * 0.6][
        :MAX_PARENT_PAGES
    ]


class Search:
    """Own one in-memory snapshot per active collection and close it on replacement."""

    def __init__(self):
        self._lock = threading.Lock()
        self._indexes = OrderedDict()

    def reset(self, root=None):
        with self._lock:
            for key in list(self._indexes):
                if root is None or key == Path(root):
                    self._indexes.pop(key)[1].close()

    def hits(self, root, question):
        folder_name = os.getenv("ME4_STRUCTURAL_ROWS_DIR")
        if os.getenv("ME4_STRUCTURAL_SEARCH") != "1" or not folder_name:
            return []
        folder = Path(folder_name).resolve()
        if not folder.is_dir():
            return []
        try:
            key = folder, structural_evidence.fingerprint(folder)
            with self._lock:
                existing = self._indexes.get(root)
                if existing is None or existing[0] != key:
                    db = sqlite3.connect(":memory:", check_same_thread=False)
                    try:
                        build(db, root, folder)
                    except BaseException:
                        db.close()
                        raise
                    self._indexes[root] = (key, db)
                    if existing is not None:
                        existing[1].close()
                else:
                    db = existing[1]
                self._indexes.move_to_end(root)
                if len(self._indexes) > MAX_CACHED_COLLECTIONS:
                    self._indexes.popitem(last=False)[1][1].close()
                ranked = rank(db, question)
        except (OSError, ValueError, sqlite3.Error):
            return []
        verified = []
        for page, ranked_rows in ranked:
            rows = current_rows(root, folder, page)
            current = set(rows)
            matching = [row for row in ranked_rows if row in current]
            if matching:
                verified.append((page, tuple(dict.fromkeys([*matching, *rows]))))
        return verified


def append_parents(evidence, hits, budget):
    """Fill remaining structural space with exact rows, preserving hybrid passages."""
    for page, rows in hits:
        if budget <= 0:
            break
        if page in evidence.passages:
            continue
        text = structural_evidence.append_rows(
            "", rows, min(budget, MAX_PAGE_CHARS)
        ).lstrip("\n")
        if text:
            evidence.passages[page] = {
                "id": page,
                "label": f"page {page}",
                "text": text,
            }
            budget -= len(text) + 1
