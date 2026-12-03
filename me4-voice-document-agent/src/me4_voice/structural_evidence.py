"""Read precomputed raster evidence for the original page it describes."""

from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re


MAX_SIDECAR_BYTES = 512 * 1024
MAX_ROW_CHARS = 350
MAX_EXTRA_CHARS = 9000
MAX_ROWS_PER_PAGE = 160
PAGE_ID = re.compile(r"[a-zA-Z0-9_.-]{1,225}")


def fingerprint(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=128)
def image_sha256(path, _fingerprint):
    with path.open("rb") as data:
        digest = sha256()
        for chunk in iter(lambda: data.read(256 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


@lru_cache(maxsize=128)
def read_sidecar(path, identity, _fingerprint):
    with path.open("rb") as data:
        raw = data.read(MAX_SIDECAR_BYTES + 1)
    if len(raw) > MAX_SIDECAR_BYTES:
        return None
    record = json.loads(raw)
    if (
        not isinstance(record, dict)
        or record.get("version") != 1
        or record.get("page") != identity
    ):
        return None
    size = record.get("size")
    if (
        not isinstance(size, list)
        or len(size) != 2
        or any(type(n) is not int or n <= 0 for n in size)
    ):
        return None
    width, height = size
    rows = record.get("rows")
    if not isinstance(rows, list) or len(rows) > MAX_ROWS_PER_PAGE:
        return None

    def valid_box(box):
        if (
            not isinstance(box, list)
            or len(box) != 4
            or any(type(n) is not int for n in box)
        ):
            return False
        x0, y0, x1, y1 = box
        return 0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height

    lines = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        line, boxes = row.get("text"), row.get("boxes")
        if (
            not isinstance(line, str)
            or not 5 <= len(line) <= MAX_ROW_CHARS
            or not line.startswith("| ")
            or not line.endswith(" |")
            or len(line.splitlines()) != 1
            or not line.isprintable()
            or not isinstance(boxes, list)
            or not 2 <= len(boxes) <= 75
            or not all(valid_box(box) for box in boxes)
        ):
            return None
        lines.append(line)
    return record.get("markdown_sha256"), record.get("image_sha256"), tuple(lines)


def cached_page(path, identity, markdown, image):
    """Return None on a miss, or the complete row tuple on a current cache entry."""
    try:
        record = read_sidecar(path, identity, fingerprint(path))
        if record is None:
            return None
        expected_markdown, expected_image, lines = record
        if sha256(markdown.encode()).hexdigest() != expected_markdown:
            return None
        stat = fingerprint(image)
        if image_sha256(image, stat) != expected_image or fingerprint(image) != stat:
            return None
        return lines
    except (OSError, ValueError, RecursionError):
        return None


def rows_for_page(identity, markdown, image_path):
    folder = os.getenv("ME4_STRUCTURAL_ROWS_DIR")
    if not folder or not image_path or not PAGE_ID.fullmatch(identity):
        return ()
    path = Path(folder) / f"{identity}.json"
    rows = cached_page(path, identity, markdown, Path(image_path)) or ()
    return tuple(novel_rows(rows, markdown)) if rows and novel_only() else rows


def append_rows(text, rows, available):
    """Append at most the available characters while keeping evidence units whole."""
    for line in rows:
        if len(line) + 1 > available:
            break
        text += "\n" + line
        available -= len(line) + 1
    return text


ROW_WORD = re.compile(r"[^\W_]+")
CELL_CODE = re.compile(r"\|\s*([A-Z]{2})\s*\|")
YEAR_TERM = re.compile(r"(?:19|20)\d\d")


def selecting():
    """Opt-in (ME4_STRUCTURAL_SELECT=1): question-relevant rows instead of file order. Not promoted."""
    return os.getenv("ME4_STRUCTURAL_SELECT") == "1"


def row_score(row, terms, years, aliases):
    """(asked words witnessed, asked years witnessed) for one self-contained row; a printed two-letter code
    witnesses its document-printed name when the question uses that name."""
    words = set(ROW_WORD.findall(row.casefold()))
    for code in CELL_CODE.findall(row):
        if name := aliases.get(code):
            words |= set(ROW_WORD.findall(name.casefold()))
    return len(terms & words), len(years & words)


def select_rows(question, page_rows, budget, aliases=None, tokens=None):
    """page_rows: [(page_id, rows)] in page rank order -> {page_id: rows to append, in source order}.
    Keep only rows that witness at least one asked word (years alone never qualify), best first within the shared
    budget, so a question-relevant row on a later page is not crowded out by unrelated rows of an earlier one."""
    terms = {t for t in (tokens or []) if t.isalpha() and len(t) >= 3}
    years = {t for t in (tokens or []) if YEAR_TERM.fullmatch(t)}
    scored = []
    for rank, (page, rows) in enumerate(page_rows):
        codes = (aliases or {}).get(page, {})
        for order, row in enumerate(rows):
            hit, period = row_score(row, terms, years, codes)
            if hit:
                scored.append((-hit, -period, rank, order, page, row))
    chosen = {}
    for *_, order, page, row in sorted(scored):
        if len(row) + 1 > budget:
            continue
        chosen.setdefault(page, []).append((order, row))
        budget -= len(row) + 1
    return {page: [row for _, row in sorted(rows)] for page, rows in chosen.items()}


NUMBER_TOKEN = re.compile(r"(?<![\w.])-?\d[\d\s,.]*\d%?|(?<![\w.])-?\d%?")
LABEL_TOKEN = re.compile(r"[^\W\d_]{2,}")


def novel_only():
    """Opt-in (ME4_STRUCTURAL_NOVEL=1): append only rows that bind something the page's own table rows do not."""
    return os.getenv("ME4_STRUCTURAL_NOVEL") == "1"


def _numbers(text):
    return {re.sub(r"[\s,]", "", n).rstrip(".") for n in NUMBER_TOKEN.findall(text)} - {
        n for n in NUMBER_TOKEN.findall(text) if re.fullmatch(r"(?:19|20)\d\d", n)}


def _labels(text):
    return {w.casefold() for w in LABEL_TOKEN.findall(text)}


def novel_rows(rows, markdown):
    """Rows whose label-value binding is not already printed in one Markdown table row of the same page.
    Only table rows count as binding: prose and flattened figure text list labels and values apart, so a row stays
    whenever any of its values is not on a table line together with the row's label."""
    lines = [(_numbers(line), _labels(line)) for line in markdown.splitlines() if line.lstrip().startswith("|")]

    def bound(label, value):
        value = value.rsplit(": ", 1)[-1]
        label_terms = _labels(label) | _numbers(label)
        numbers, words = _numbers(value), _labels(value)
        if not numbers and not words:
            return True
        return any((not label_terms or label_terms <= terms | nums) and
                   (numbers <= nums if numbers else words <= terms) for nums, terms in lines)

    kept = []
    for row in rows:
        cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
        label, values = (cells[1], cells[2:]) if len(cells) >= 3 else (cells[0], cells[1:])
        if any(not bound(label, part) for value in values for part in re.split(r";\s*", value)):
            kept.append(row)
    return kept
