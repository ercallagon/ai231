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
MAX_EXCERPT = 3_000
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
                and not any(part.startswith(".") for part in path.relative_to(root).parts)):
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
    return dict(row) | {"text": " ".join(row["text"].split())[:MAX_EXCERPT]}


def retrieve(db, question):
    tokens = dict.fromkeys(
        token for token in re.findall(r"[^\W_]+", question.casefold()) if token not in STOP_WORDS
    )
    if not tokens:
        return []
    query = " OR ".join(f'"{token}"' for token in list(tokens)[:32])
    db.row_factory = sqlite3.Row
    try:
        rows = db.execute(
            "SELECT * FROM evidence WHERE evidence MATCH ? ORDER BY bm25(evidence), rowid LIMIT 6",
            (query,),
        )
        return [excerpt(row) for row in rows]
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
