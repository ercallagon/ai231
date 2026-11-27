"""Local native, OCR, and embedding checkpoints in the evidence database."""

from contextlib import closing, contextmanager
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
import threading
from time import monotonic
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
import csv

from . import tables

from .index import (EVIDENCE_SCHEMA, IMAGE_SUFFIXES, evidence_id, excerpt, extract, image_size, index_root,
                    input_files, retrieve, table_exists)


MODEL = "BAAI/bge-small-en-v1.5"
MODEL_FILES = ("config.json", "model_optimized.onnx", "special_tokens_map.json",
               "tokenizer.json", "tokenizer_config.json")
VERSION = "1"
VISION_SUFFIXES = {".pdf", ".pptx", *IMAGE_SUFFIXES}
OCR_LONG_SIDE = 4000  # larger photos are halved until they fit: bounded Pi memory and OCR time
IMAGE_COVERAGE = 0.15
OCR_DPI = 180
BATCH_SIZE = 16
DIMENSIONS = 384


def enabled(db):
    return table_exists(db, "progressive_config")


@contextmanager
def writer(path):
    try:
        import fcntl
    except ImportError:
        raise ValueError("Progressive ingest requires a Unix-style file lock.") from None
    with path.open("a+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Progressive ingest is already running for this database.") from None
        with closing(sqlite3.connect(path)) as db:
            db.row_factory = sqlite3.Row
            yield db


def asset_digest(folder, names):
    from hashlib import file_digest

    digest = sha256()
    for name in names:
        with (folder / name).open("rb") as asset:
            digest.update(file_digest(asset, "sha256").digest())
    return digest.hexdigest()


# FTS5 cannot index its UNINDEXED columns, so every "WHERE path=?" on evidence read the whole corpus: on a cold
# 1,553-file import (laptop, 888 MiB) per-file cleanup took 418 of 547 s and grew quadratically, and the Pi published
# nothing in 33 min. This side table maps each passage to its file and FTS5 rowid; status counts come from it too.
PASSAGES_SCHEMA = ("CREATE TABLE IF NOT EXISTS progressive_passages (id TEXT PRIMARY KEY, path TEXT NOT NULL, "
                   "fts INTEGER NOT NULL)", "CREATE INDEX IF NOT EXISTS progressive_passages_path "
                   "ON progressive_passages (path)",
                   "CREATE TABLE IF NOT EXISTS progressive_progress (key TEXT PRIMARY KEY, value INTEGER NOT NULL)")
COMMIT_FILES, COMMIT_SECONDS = 32, 1.0  # native evidence becomes searchable batch by batch


def ensure_passages(db):
    """Create (and for an older index, backfill once) the passage side table. Call inside a write transaction."""
    fresh = not table_exists(db, "progressive_passages")
    for statement in PASSAGES_SCHEMA:
        db.execute(statement)
    if fresh:
        db.execute("INSERT INTO progressive_passages SELECT id, path, rowid FROM evidence")


def add_passage(db, identity, path, locator, digest, text):
    cursor = db.execute("INSERT INTO evidence VALUES (?, ?, ?, ?, ?)", (identity, path, locator, digest, text))
    db.execute("INSERT INTO progressive_passages VALUES (?, ?, ?)", (identity, path, cursor.lastrowid))


def forget_source(db, path):
    if table_exists(db, "progressive_visual_pages"):
        db.execute("DELETE FROM progressive_visual_hints WHERE id IN "
                   "(SELECT id FROM progressive_visual_pages WHERE path=?)", (path,))
        db.execute("DELETE FROM progressive_visual_pages WHERE path=?", (path,))
    db.execute("DELETE FROM progressive_vectors WHERE id IN (SELECT id FROM progressive_passages WHERE path=?)", (path,))
    db.execute("DELETE FROM evidence WHERE rowid IN (SELECT fts FROM progressive_passages WHERE path=?)", (path,))
    db.execute("DELETE FROM progressive_passages WHERE path=?", (path,))
    db.execute("DELETE FROM progressive_sources WHERE path=?", (path,))
    tables.forget(db, path)


def publish_native(db, root, settings):
    from pptx.exc import PackageNotFoundError

    errors = (OSError, ValueError, RuntimeError, BadZipFile, PackageNotFoundError, ParseError, UnicodeDecodeError,
              csv.Error, KeyError)  # python-pptx raises KeyError for a ZIP without OOXML parts
    reused = indexed = 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        if enabled(db):
            if dict(db.execute("SELECT key, value FROM progressive_config")) != settings:
                raise ValueError("Progressive settings changed. Use a new database for different sources or assets.")
        else:
            if table_exists(db, "evidence"):
                raise ValueError("Progressive ingest needs a separate database from the default index.")
            db.execute(EVIDENCE_SCHEMA)
            db.execute("CREATE TABLE progressive_config (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE progressive_sources (path TEXT PRIMARY KEY, digest TEXT, "
                       "ocr_done INTEGER NOT NULL, native_error TEXT, ocr_error TEXT)")
            db.execute("CREATE TABLE progressive_vectors (id TEXT PRIMARY KEY, vector BLOB NOT NULL)")
            db.executemany("INSERT INTO progressive_config VALUES (?, ?)", settings.items())
        ensure_passages(db)
        previous = {row["path"]: row for row in db.execute("SELECT * FROM progressive_sources")}
        files = list(input_files(root))
        db.executemany("INSERT OR REPLACE INTO progressive_progress VALUES (?, ?)",
                       (("native_total", len(files)), ("native_done", 0)))
    # Each batch commits its files whole (sources, passages, tables), so readers see complete files as they land and
    # an interrupted import resumes from the last committed file.
    batch_started, pending = monotonic(), 0
    db.execute("BEGIN IMMEDIATE")
    try:
        for done, path in enumerate(files, 1):
            name = str(path)
            old = previous.pop(name, None)
            digest = failure = None
            chunks, found = [], []
            try:
                data = path.read_bytes()
                digest = sha256(data).hexdigest()
                if old is not None and digest == old["digest"] and old["native_error"] is None:
                    reused += 1
                    chunks = None
                else:
                    chunks = list(extract(path, data, found))
            except errors as error:
                failure = type(error).__name__
                chunks, found = [], []
            if chunks is not None:
                if old is not None:
                    forget_source(db, name)
                needs_ocr = path.suffix.lower() in VISION_SUFFIXES and failure is None
                db.execute("INSERT INTO progressive_sources VALUES (?, ?, ?, ?, NULL)",
                           (name, digest, int(not needs_ocr), failure))
                for locator, body in chunks:
                    add_passage(db, evidence_id(root, path, digest, locator), name, locator, digest, body)
                tables.store(db, path, digest, found, lambda locator, path=path, digest=digest:
                             evidence_id(root, path, digest, locator))
                indexed += failure is None
            pending += 1
            if pending >= COMMIT_FILES or monotonic() - batch_started >= COMMIT_SECONDS or done == len(files):
                db.execute("UPDATE progressive_progress SET value=? WHERE key='native_done'", (done,))
                db.commit()
                db.execute("BEGIN IMMEDIATE")
                batch_started, pending = monotonic(), 0
        for name in previous:
            forget_source(db, name)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return reused, indexed


def slide_picture(slide, area):
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    return max((shape for shape in slide.shapes if shape.shape_type == MSO_SHAPE_TYPE.PICTURE
                and shape.width * shape.height / area >= IMAGE_COVERAGE),
               key=lambda shape: shape.width * shape.height, default=None)


def visual_pages(path, data):
    import pymupdf
    from pptx import Presentation

    if path.suffix.lower() in IMAGE_SUFFIXES:
        width, height = image_size(data)
        pixmap = pymupdf.Pixmap(data)
        if pixmap.alpha:
            pixmap = pymupdf.Pixmap(pixmap, 0)
        if pixmap.colorspace is None or pixmap.colorspace.n not in {1, 3}:
            pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
        steps = 0
        while max(width, height) >> steps > OCR_LONG_SIDE:
            steps += 1
        if steps:
            pixmap.shrink(steps)
        yield "image", pixmap
    elif path.suffix.lower() == ".pdf":
        with pymupdf.open(stream=data, filetype="pdf") as document:
            for number, page in enumerate(document, 1):
                coverage = max((abs(pymupdf.Rect(item["bbox"]) & page.rect) / abs(page.rect)
                                for item in page.get_image_info()), default=0)
                if coverage >= IMAGE_COVERAGE:
                    yield f"page {number}", page.get_pixmap(dpi=OCR_DPI)
    else:
        deck = Presentation(BytesIO(data))
        area = deck.slide_width * deck.slide_height
        for number, slide in enumerate(deck.slides, 1):
            if picture := slide_picture(slide, area):
                yield f"slide {number}", pymupdf.Pixmap(picture.image.blob)


def enrich_ocr(db, root, tessdata):
    import pymupdf
    from pptx.exc import PackageNotFoundError

    errors = (OSError, ValueError, RuntimeError, BadZipFile, PackageNotFoundError, KeyError)
    pending = db.execute("SELECT path, digest FROM progressive_sources WHERE ocr_done=0 ORDER BY path").fetchall()
    completed = pages = 0
    for name, digest in pending:
        path = Path(name)
        blocks = []
        try:
            data = path.read_bytes()
            if sha256(data).hexdigest() != digest:
                raise ValueError("source_changed")
            for locator, image in visual_pages(path, data):
                with pymupdf.open("pdf", image.pdfocr_tobytes(
                    language="eng", tessdata=str(tessdata),
                )) as text_pdf:
                    blocks.append((locator, text_pdf[0].get_text(sort=True).strip()))
        except errors as error:
            failure = "source_changed" if error.args == ("source_changed",) else type(error).__name__
            with db:
                db.execute("UPDATE progressive_sources SET ocr_error=? WHERE path=?", (failure, name))
            continue
        with db:
            native = {row["id"]: (row["rowid"], row["text"]) for row in db.execute(
                "SELECT e.rowid, e.id, e.text FROM evidence e WHERE e.rowid IN "
                "(SELECT fts FROM progressive_passages WHERE path=?)", (name,),
            )}
            for locator, text in blocks:
                if not text:
                    continue
                identity = evidence_id(root, path, digest, locator)
                if identity in native:
                    rowid, body = native[identity]
                    db.execute("UPDATE evidence SET text=? WHERE rowid=?", (body + "\n" + text, rowid))
                else:
                    add_passage(db, identity, name, locator, digest, text)
            db.execute("UPDATE progressive_sources SET ocr_done=1, ocr_error=NULL WHERE path=?", (name,))
        completed += 1
        pages += len(blocks)
    return completed, pages


def load_model(path):
    try:
        from fastembed import TextEmbedding
    except ImportError:
        raise ValueError("Install FastEmbed in the progressive ingest environment.") from None
    return TextEmbedding(
        model_name=MODEL, threads=2, providers=["CPUExecutionProvider"],
        specific_model_path=str(path), local_files_only=True,
    )


def enrich_bge(db, model_path):
    pending = db.execute(
        "SELECT e.id, e.text FROM evidence e JOIN progressive_sources s ON e.path=s.path "
        "LEFT JOIN progressive_vectors v ON e.id=v.id WHERE s.ocr_done=1 AND v.id IS NULL ORDER BY e.rowid"
    ).fetchall()
    if not pending:
        return 0
    model = load_model(model_path)
    import numpy as np

    for offset in range(0, len(pending), BATCH_SIZE):
        batch = pending[offset:offset + BATCH_SIZE]
        vectors = np.asarray(list(model.passage_embed(
            [" ".join(row["text"].split()) for row in batch], batch_size=BATCH_SIZE,
        )), dtype="<f4")
        if vectors.shape != (len(batch), DIMENSIONS) or not np.isfinite(vectors).all():
            raise ValueError("BGE returned invalid passage vectors.")
        with db:
            db.executemany("INSERT INTO progressive_vectors VALUES (?, ?)", (
                (row["id"], vector.tobytes()) for row, vector in zip(batch, vectors, strict=True)
            ))
    return len(pending)


def status(db, *, visual_hints=True):
    if not enabled(db):
        raise ValueError("No progressive index. Run ingest --progressive first.")
    files, pending = db.execute(
        "SELECT count(*), count(*) FILTER (WHERE ocr_done=0) FROM progressive_sources",
    ).fetchone()
    side = table_exists(db, "progressive_passages")
    passages = db.execute("SELECT count(*) FROM " + ("progressive_passages" if side else "evidence")).fetchone()[0]
    vectors = db.execute("SELECT count(*) FROM progressive_vectors").fetchone()[0]
    progress = dict(db.execute("SELECT key, value FROM progressive_progress")) if table_exists(
        db, "progressive_progress") else {}
    native_total = progress.get("native_total", files)
    native_pending = max(0, native_total - progress.get("native_done", native_total))
    failures = [dict(row) for row in db.execute(
        "SELECT path, native_error, ocr_error FROM progressive_sources "
        "WHERE native_error IS NOT NULL OR ocr_error IS NOT NULL ORDER BY path",
    )]
    if native_pending:
        state = "indexing"  # native text is still arriving: a missing answer may simply not be indexed yet
    elif failures:
        state = "incomplete"
    elif pending or vectors < passages:
        state = "enriching"
    else:
        searchable_hints = (not passages and visual_hints and table_exists(db, "progressive_visual_hints")
                            and db.execute("SELECT 1 FROM progressive_visual_hints LIMIT 1").fetchone())
        state = "ready" if passages or searchable_hints else "empty"
    return {"state": state, "files": files, "ocr_pending": pending, "passages": passages,
            "vectors": vectors, "failures": failures, "native_total": native_total, "native_pending": native_pending}


def dense_ready(index):
    """BGE serves once enrichment has finished for every file that indexed. Files that failed alone ('incomplete')
    do not hold the rest back: Pi 2026-11-27, one corrupt PDF in a ZIP kept a whole uploaded corpus on FTS5."""
    return (index["state"] == "ready" or (index["state"] == "incomplete" and index["passages"] > 0
                                          and not index["ocr_pending"] and index["vectors"] >= index["passages"]))


def ingest(db_path, root, tessdata, model_path):
    root = index_root(root)
    tessdata, model_path = tessdata.resolve(strict=True), model_path.resolve(strict=True)
    settings = {"root": str(root), "version": VERSION, "ocr": asset_digest(tessdata, ("eng.traineddata",)),
                "model": asset_digest(model_path, MODEL_FILES)}
    with writer(db_path) as db:
        if not enabled(db) and table_exists(db, "evidence"):
            raise ValueError("Progressive ingest needs a separate database from the default index.")
        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise ValueError("Progressive ingest requires SQLite WAL on a local filesystem.")
        started = monotonic()
        reused, indexed = publish_native(db, root, settings)
        native_s, prior = monotonic() - started, status(db)
        ocr_done, ocr_pages = enrich_ocr(db, root, tessdata)
        ocr_s = monotonic() - started - native_s
        embedded = enrich_bge(db, model_path)
        bge_s = monotonic() - started - native_s - ocr_s
        return status(db) | {"native_reused": reused, "native_processed": indexed,
                             "ocr_files_processed": ocr_done, "ocr_pages_processed": ocr_pages,
                             "vectors_reused": prior["vectors"], "vectors_processed": embedded,
                             "stage_seconds": {"native": round(native_s, 1), "ocr": round(ocr_s, 1),
                                               "bge": round(bge_s, 1)}}


# Pi 2026-11-27: each dense query re-hashed the model files (52 ms) and reloaded ONNX (140 ms) around a 17 ms embed.
# The digest is cached per file size and mtime, so a changed model is still detected; the loaded model is reused.
_MODELS = {}
_MODELS_LOCK = threading.Lock()


def indexed_model(db, model_path):
    model_path = model_path.resolve(strict=True)
    expected = db.execute("SELECT value FROM progressive_config WHERE key='model'").fetchone()[0]
    files = tuple((name, (model_path / name).stat().st_size, (model_path / name).stat().st_mtime_ns)
                  for name in MODEL_FILES)
    with _MODELS_LOCK:
        cached = _MODELS.get(model_path)
        if cached is None or cached[0] != files:
            cached = _MODELS[model_path] = (files, asset_digest(model_path, MODEL_FILES), None)
        if cached[1] != expected:
            raise ValueError("BGE model files differ from the model used by this index.")
        if cached[2] is None:
            cached = _MODELS[model_path] = (files, cached[1], load_model(model_path))
        return cached[2]


def visual_page_count(path, data):
    if path.suffix.lower() == ".pdf":
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            return len(pdf)
    from pptx import Presentation

    return len(Presentation(BytesIO(data)).slides)


def import_visual_hints(db_path, records_path, model_path):
    """Import local JSONL descriptions keyed by original file, digest and page/slide."""
    import numpy as np

    fields = ("id", "path", "locator", "digest", "description")
    with writer(db_path.resolve(strict=True)) as db:
        if not enabled(db):
            raise ValueError("Visual hints require a progressive index.")
        root = Path(db.execute("SELECT value FROM progressive_config WHERE key='root'").fetchone()[0])
        validated = {}
        pages = {}
        descriptions = []
        for number, line in enumerate(records_path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not all(isinstance(row.get(field), str) and row[field].strip()
                                                    for field in fields):
                raise ValueError(f"Invalid visual hint at line {number}.")
            identity, name, locator, digest, description = (row[field] for field in fields)
            path = Path(name)
            suffix = path.suffix.lower()
            if suffix not in VISION_SUFFIXES or not path.is_relative_to(root) or path.resolve() != path:
                raise ValueError(f"Invalid visual source path at line {number}.")
            if path not in validated:
                indexed = db.execute("SELECT digest FROM progressive_sources WHERE path=? AND native_error IS NULL",
                                     (name,)).fetchone()
                if indexed is None:
                    raise ValueError(f"Visual source is not indexed at line {number}.")
                data = path.read_bytes()
                actual_digest = sha256(data).hexdigest()
                if actual_digest != indexed[0]:
                    raise ValueError(f"Visual source changed at line {number}.")
                validated[path] = actual_digest, visual_page_count(path, data)
            actual_digest, count = validated[path]
            unit = "page" if suffix == ".pdf" else "slide"
            match = re.fullmatch(rf"{unit} ([1-9][0-9]*)", locator)
            if (not match or int(match[1]) > count or digest != actual_digest or identity in pages
                    or identity != evidence_id(root, path, digest, locator)):
                raise ValueError(f"Invalid or duplicate visual provenance at line {number}.")
            pages[identity] = (identity, name, locator, digest)
            descriptions.append(" ".join(description.split()))
        if not pages:
            raise ValueError("No visual hints to import.")

        model = indexed_model(db, model_path)
        vectors = np.asarray(list(model.passage_embed(descriptions, batch_size=BATCH_SIZE)), dtype="<f4")
        if vectors.shape != (len(pages), DIMENSIONS) or not np.isfinite(vectors).all():
            raise ValueError("BGE returned invalid visual hint vectors.")
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS progressive_visual_pages (id TEXT PRIMARY KEY, "
                       "path TEXT NOT NULL, locator TEXT NOT NULL, digest TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS progressive_visual_hints (id TEXT PRIMARY KEY "
                       "REFERENCES progressive_visual_pages(id), description TEXT NOT NULL, vector BLOB NOT NULL)")
            db.executemany("INSERT OR IGNORE INTO progressive_visual_pages VALUES (?, ?, ?, ?)", pages.values())
            db.executemany("INSERT INTO progressive_visual_hints VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE "
                           "SET description=excluded.description, vector=excluded.vector", (
                (identity, description, vector.tobytes())
                for identity, description, vector in zip(pages, descriptions, vectors, strict=True)
            ))
    return {"visual_hints_imported": len(pages)}


def retrieve_dense(db, question, model_path, *, visual_hints=True):
    model = indexed_model(db, model_path)
    import numpy as np

    rows = db.execute(
        "SELECT e.*, v.vector FROM evidence e JOIN progressive_vectors v ON e.id=v.id ORDER BY e.rowid",
    ).fetchall()
    if visual_hints and table_exists(db, "progressive_visual_hints"):
        # Only the hint vector participates in retrieval. The text comes from the original index.
        original_text = {row["id"]: row["text"] for row in rows}
        rows.extend(dict(row) | {"text": original_text.get(row["id"], "")} for row in db.execute(
            "SELECT p.*, h.vector FROM progressive_visual_pages p JOIN progressive_visual_hints h USING (id) "
            "JOIN progressive_sources s ON p.path=s.path AND p.digest=s.digest ORDER BY h.rowid",
        ))
    if not rows:
        return retrieve(db, question)
    vectors = np.stack([np.frombuffer(row["vector"], dtype="<f4") for row in rows])
    query = next(model.query_embed(question))
    if query.shape != (DIMENSIONS,) or not np.isfinite(query).all():
        raise ValueError("BGE returned an invalid query vector.")
    hits = np.argsort(-(vectors @ query), kind="stable")[:6]
    semantic = [excerpt({key: rows[i][key] for key in rows[i].keys() if key != "vector"}) for i in hits]

    candidates = {}
    scores = {}
    best_rank = {}
    for ranking in (retrieve(db, question), semantic):
        seen = set()
        for row in ranking:
            identity = row["id"]
            if identity in seen:
                continue
            seen.add(identity)
            rank = len(seen)
            candidates[identity] = row
            scores[identity] = scores.get(identity, 0) + 1 / (60 + rank)
            best_rank[identity] = min(rank, best_rank.get(identity, rank))
    # Break score ties by best rank, then by first appearance (FTS5 first).
    ranked = sorted(scores, key=lambda identity: (-scores[identity], best_rank[identity]))
    return [candidates[identity] for identity in ranked[:6]]
