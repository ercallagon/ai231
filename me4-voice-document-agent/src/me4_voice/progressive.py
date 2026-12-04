"""Local native, OCR, and embedding checkpoints in the evidence database."""

from collections import deque
from contextlib import closing, contextmanager
from hashlib import file_digest, sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
from time import monotonic
from zipfile import BadZipFile

from . import tables

from .index import (EVIDENCE_SCHEMA, IMAGE_SUFFIXES, evidence_id, excerpt, extract, fuse_headings, heading_matches,
                    image_size, index_root, input_files, lexical_scored, question_tokens, retrieve, table_exists)


MODEL = "BAAI/bge-small-en-v1.5"
MODEL_FILES = ("config.json", "model_optimized.onnx", "special_tokens_map.json",
               "tokenizer.json", "tokenizer_config.json")
VERSION = "1"
VISION_SUFFIXES = {".pdf", ".pptx", *IMAGE_SUFFIXES}
OCR_LONG_SIDE = 4000  # larger photos are halved until they fit: bounded Pi memory and OCR time
IMAGE_COVERAGE = 0.15
OCR_DPI = 180
OCR_RASTER_DPI = 150
OCR_LAYERED_SCAN_DPI = 132
OCR_PAGE_BATCH = 8
PRIORITY_OCR_MAX_BYTES = 8 * 1024 * 1024
PRIORITY_OCR_PAGES = 16
PRIORITY_OCR_SECONDS = 12
OCR_NATIVE_WORDS = 40
BATCH_SIZE = 16
# A batch is padded to its longest passage. Passages are batched by length inside a bounded run of the index order
# (WSL 2026-12-04: padded/real tokens 1.42 -> about 1.1, vectors bit-identical), so early files are still embedded first.
LENGTH_WINDOW = 16 * BATCH_SIZE
MAX_INPUT_CHARS = 2_000  # about BGE's 512 tokens: longer passages pad alike
MAX_TOKENS = 512  # BGE-small's input length, special tokens included
NATIVE_BGE_HEAD_START = 4  # batches after priority OCR before sharing the worker with the regular OCR queue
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
    digest = sha256()
    for name in names:
        with (folder / name).open("rb") as asset:
            digest.update(file_digest(asset, "sha256").digest())
    return digest.hexdigest()


# FTS5 cannot index its UNINDEXED columns, so every "WHERE path=?" on evidence read the whole corpus: on a cold
# 1,553-file import (laptop, 888 MiB) per-file cleanup took 418 of 547 s and grew quadratically, and the Pi published
# nothing in 33 min. This side table maps each passage to its file and FTS5 rowid; status counts come from it too.
PASSAGES_SCHEMA = ("CREATE TABLE IF NOT EXISTS progressive_passages (id TEXT PRIMARY KEY, path TEXT NOT NULL, "
                   "fts INTEGER NOT NULL, locator TEXT, embed INTEGER NOT NULL DEFAULT 1)", "CREATE INDEX IF NOT EXISTS progressive_passages_path "
                   "ON progressive_passages (path)",
                   "CREATE INDEX IF NOT EXISTS progressive_passages_fts ON progressive_passages (fts)",
                   "CREATE TABLE IF NOT EXISTS progressive_progress (key TEXT PRIMARY KEY, value INTEGER NOT NULL)")
COMMIT_FILES, COMMIT_SECONDS = 32, 1.0
# CSV and spreadsheet row groups are answered exactly by the table route and stay FTS5-searchable; their column summary
# is still embedded. Laptop 2026-11-28, cold 1,553-file corpus: row groups were 62,177 of 70,561 passages and BGE ran
# at ~160 passages/min, a projected 7.3 h (BGE never finished on the Pi). One SQL predicate over the side table.
# Stored per passage as `embed`, so status counts and the heading scan never pattern-match 70k rows per question.
TABLE_ROWS = ("((lower(path) LIKE '%.csv' OR lower(path) LIKE '%.tsv' OR lower(path) LIKE '%.xlsx') "
              "AND (locator GLOB 'rows *' OR locator GLOB 'sheet *, rows *'))")


def table_rows(path, locator):
    """TABLE_ROWS in Python, for a passage being added."""
    return (Path(path).suffix.lower() in {".csv", ".tsv", ".xlsx"}
            and (locator.startswith("rows ") or (locator.startswith("sheet ") and ", rows " in locator)))  # native evidence becomes searchable batch by batch


def ensure_passages(db):
    """Create (and for an older index, backfill once) the passage side table. Call inside a write transaction."""
    fresh = not table_exists(db, "progressive_passages")
    for statement in PASSAGES_SCHEMA:
        db.execute(statement)
    if fresh:
        db.execute(f"INSERT INTO progressive_passages SELECT id, path, rowid, locator, NOT {TABLE_ROWS} FROM evidence")
    elif "locator" not in {row[1] for row in db.execute("PRAGMA table_info(progressive_passages)")}:
        db.execute("ALTER TABLE progressive_passages ADD COLUMN locator TEXT")  # an index from before locators
        db.execute("UPDATE progressive_passages SET locator=(SELECT locator FROM evidence WHERE rowid=fts)")
    if "embed" not in {row[1] for row in db.execute("PRAGMA table_info(progressive_passages)")}:
        db.execute("ALTER TABLE progressive_passages ADD COLUMN embed INTEGER NOT NULL DEFAULT 1")
        db.execute(f"UPDATE progressive_passages SET embed=0 WHERE {TABLE_ROWS}")


def deck_context_enabled(db):
    return any(row[1] == "deck_context" for row in db.execute("PRAGMA table_info(evidence)"))


def embedding_text(db):
    # The same input is hashed for seed/package reuse. A pre-context PPTX vector must be rebuilt.
    return ("coalesce(e.deck_context || ' ', '') || e.text"
            if deck_context_enabled(db) else "e.text")


def add_passage(db, identity, path, locator, digest, text, deck_context=""):
    fields = (identity, path, locator, digest, text)
    if deck_context:
        cursor = db.execute(
            "INSERT INTO evidence(id,path,locator,digest,text,deck_context) VALUES (?,?,?,?,?,?)",
            (*fields, deck_context),
        )
    else:
        cursor = db.execute("INSERT INTO evidence(id,path,locator,digest,text) VALUES (?,?,?,?,?)", fields)
    db.execute("INSERT INTO progressive_passages VALUES (?, ?, ?, ?, ?)",
               (identity, path, cursor.lastrowid, locator, int(not table_rows(path, locator))))


def forget_source(db, path):
    if table_exists(db, "progressive_visual_pages"):
        if table_exists(db, "progressive_visual_fts"):
            db.execute("DELETE FROM progressive_visual_fts WHERE rowid IN "
                       "(SELECT h.rowid FROM progressive_visual_hints h JOIN progressive_visual_pages p USING (id) "
                       "WHERE p.path=?)", (path,))
        db.execute("DELETE FROM progressive_visual_hints WHERE id IN "
                   "(SELECT id FROM progressive_visual_pages WHERE path=?)", (path,))
        db.execute("DELETE FROM progressive_visual_pages WHERE path=?", (path,))
    db.execute("DELETE FROM progressive_vectors WHERE id IN (SELECT id FROM progressive_passages WHERE path=?)", (path,))
    db.execute("DELETE FROM evidence WHERE rowid IN (SELECT fts FROM progressive_passages WHERE path=?)", (path,))
    db.execute("DELETE FROM progressive_passages WHERE path=?", (path,))
    db.execute("DELETE FROM progressive_sources WHERE path=?", (path,))
    if table_exists(db, "progressive_ocr"):
        db.execute("DELETE FROM progressive_ocr WHERE path=?", (path,))
    tables.forget(db, path)


def publish_native(db, root, settings, include=None):
    # One file's parser error, of any type, fails that file alone and is reported by class (python-pptx raises
    # KeyError, lxml XMLSyntaxError, MuPDF FzErrorBase). Database errors are outside the try and still stop the run.
    errors = Exception
    reused = indexed = 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        if enabled(db):
            if dict(db.execute("SELECT key, value FROM progressive_config")) != settings:
                raise ValueError("Progressive settings changed. Use a new database for different sources or assets.")
        else:
            if table_exists(db, "evidence"):
                raise ValueError("Progressive ingest needs a separate database from the default index.")
            db.execute(EVIDENCE_SCHEMA.removesuffix(")") + ", deck_context)")
            db.execute("CREATE TABLE progressive_config (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE progressive_sources (path TEXT PRIMARY KEY, digest TEXT, "
                       "ocr_done INTEGER NOT NULL, native_error TEXT, ocr_error TEXT)")
            db.execute("CREATE TABLE progressive_vectors (id TEXT PRIMARY KEY, vector BLOB NOT NULL)")
            db.executemany("INSERT INTO progressive_config VALUES (?, ?)", settings.items())
        ensure_passages(db)
        if "parser" not in {row[1] for row in db.execute("PRAGMA table_info(progressive_sources)")}:
            db.execute("ALTER TABLE progressive_sources ADD COLUMN parser TEXT")  # an index from before the stamp
        context_enabled = deck_context_enabled(db)
        previous = {row["path"]: row for row in db.execute("SELECT * FROM progressive_sources")}
        files = [path for path in input_files(root) if include is None or include(path)]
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
                stale_table = path.suffix.lower() in tables.TABLE_SUFFIXES and (
                    old is None or old["parser"] != tables.PARSER)
                if old is not None and digest == old["digest"] and old["native_error"] is None and not stale_table:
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
                db.execute("INSERT INTO progressive_sources (path, digest, ocr_done, native_error, ocr_error, parser) "
                           "VALUES (?, ?, ?, ?, NULL, ?)", (name, digest, int(not needs_ocr), failure,
                                                             tables.PARSER if path.suffix.lower() in
                                                             tables.TABLE_SUFFIXES else None))
                context = ""
                if context_enabled and path.suffix.lower() == ".pptx":
                    cover = next((body for locator, body in chunks if locator == "slide 1"), "")
                    context = " ".join(cover.splitlines()[:3])[:400]
                for locator, body in chunks:
                    add_passage(db, evidence_id(root, path, digest, locator), name, locator, digest, body,
                                context if locator != "slide 1" else "")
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


def ocr_pixmap(data):
    """Image bytes -> an RGB pixmap without alpha, which MuPDF's OCR writer reads.
    Corvane 2026-12-02: a slide's transparent PNG chart raised "PDFOCR cannot write alpha channel" and stopped the
    import, and a greyscale permit scan OCRed to empty text (the same pixels as RGB read every line)."""
    import pymupdf

    pixmap = pymupdf.Pixmap(data)
    if pixmap.alpha:
        pixmap = pymupdf.Pixmap(pixmap, 0)
    if pixmap.colorspace is None or pixmap.colorspace.n != 3:
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
    return pixmap


def visual_pages(path, data):
    import pymupdf
    from pptx import Presentation

    if path.suffix.lower() in IMAGE_SUFFIXES:
        width, height = image_size(data)
        pixmap = ocr_pixmap(data)
        steps = 0
        while max(width, height) >> steps > OCR_LONG_SIDE:
            steps += 1
        if steps:
            pixmap.shrink(steps)
        yield "image", pixmap
    elif path.suffix.lower() == ".pdf":
        with pymupdf.open(stream=data, filetype="pdf") as document:
            yield from pdf_visual_pages(document, 0, len(document))
    else:
        deck = Presentation(BytesIO(data))
        area = deck.slide_width * deck.slide_height
        for number, slide in enumerate(deck.slides, 1):
            if picture := slide_picture(slide, area):
                yield f"slide {number}", ocr_pixmap(picture.image.blob)


def mask_native_words(image, words, matrix, dpi):
    """Blank already indexed word boxes on the OCR raster. Original PDF pixels stay intact for citations."""
    import numpy as np
    import pymupdf

    pixels = np.array(image.samples_mv, dtype=np.uint8).reshape(image.height, image.width, 3)
    for word in words:
        box = (pymupdf.Rect(word[:4]) * matrix).irect
        # Allow a small offset between a hidden OCR text layer and the printed text beneath it.
        x0, y0 = max(0, box.x0 - image.x - 2), max(0, box.y0 - image.y - 2)
        x1, y1 = min(image.width, box.x1 - image.x + 2), min(image.height, box.y1 - image.y + 2)
        if x1 > x0 and y1 > y0:
            pixels[y0:y1, x0:x1] = 255
    masked = pymupdf.Pixmap(pymupdf.csRGB, image.width, image.height, pixels.tobytes(), False)
    masked.set_dpi(dpi, dpi)
    return masked


def pdf_visual_pages(document, start, end):
    import pymupdf

    for index in range(start, end):
        page = document[index]
        area = abs(page.rect)
        regions = [region for item in page.get_image_info()
                   if abs(region := pymupdf.Rect(item["bbox"]) & page.rect) >= IMAGE_COVERAGE * area]
        if not regions:
            continue
        words = [word for word in page.get_text("words") if "\ufffd" not in word[4]]
        dense = len(words) >= OCR_NATIVE_WORDS
        clip = page.rect
        dpi = OCR_RASTER_DPI
        if dense:
            # A text layer does not establish that captions, diagrams, or labels in the image are searchable.
            clip = pymupdf.Rect()
            for region in regions:
                clip |= region
            dpi = OCR_LAYERED_SCAN_DPI if any(abs(r) >= .9 * area for r in regions) else OCR_DPI
        dpi = max(1, min(dpi, int(OCR_LONG_SIDE * 72 / max(clip.width, clip.height))))
        image = page.get_pixmap(dpi=dpi, clip=clip, colorspace=pymupdf.csRGB)
        if dense:
            matrix = page.rotation_matrix * pymupdf.Matrix(dpi / 72, dpi / 72)
            image = mask_native_words(image, words, matrix, dpi)
        yield f"page {index + 1}", image


def enrich_ocr(db, root, tessdata, *, priority=False, after_checkpoint=None, input_full=None):
    """input_full(text) -> True when text already fills BGE's input, so appended OCR cannot change its vector."""
    import pymupdf

    # Corvane 2026-12-02: MuPDF's FzErrorBase is not a RuntimeError, escaped a type list here and stopped the import.
    # Any error from reading or OCRing one file now fails that file alone; the database writes are outside the try.
    errors = Exception
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS progressive_ocr (path TEXT PRIMARY KEY, "
                   "examined INTEGER NOT NULL, total INTEGER NOT NULL, attempted INTEGER NOT NULL)")
    pending = db.execute("SELECT s.path, digest, coalesce(p.examined, 0), coalesce(p.attempted, 0) "
                         "FROM progressive_sources s LEFT JOIN progressive_ocr p USING (path) WHERE ocr_done=0")
    signatures = {}

    def signature(path):
        stat = path.stat()
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns

    def size(row):
        try:
            signatures[row[0]] = signature(Path(row[0]))
            return signatures[row[0]][2]
        except OSError:
            return 0  # record this file's failure in the processing loop

    queue = deque(sorted(pending.fetchall(), key=lambda row: (size(row), row[0])))
    if priority:
        # Give small originals a bounded head start. The normal pass retains every unfinished source.
        queue = deque(row for row in queue if (
            Path(row[0]).suffix.lower() in {".pdf", *IMAGE_SUFFIXES}
            and 0 < signatures.get(row[0], (0, 0, 0))[2] <= PRIORITY_OCR_MAX_BYTES))
    checked = set()
    completed = pages = examined = 0
    deadline = monotonic() + PRIORITY_OCR_SECONDS

    def ocr(images, *, compress=True):
        for locator, image in images:
            with pymupdf.open("pdf", image.pdfocr_tobytes(compress=compress, language="eng", tessdata=str(tessdata))) as text_pdf:
                yield locator, text_pdf[0].get_text(sort=True).strip()

    while queue and (not priority or (examined < PRIORITY_OCR_PAGES and monotonic() < deadline)):
        name, digest, start, attempted = queue.popleft()
        path = Path(name)
        try:
            if signature(path) != signatures.get(name):
                raise ValueError("source_changed")
            if name not in checked:
                with path.open("rb") as source:
                    if file_digest(source, "sha256").hexdigest() != digest:
                        raise ValueError("source_changed")
                checked.add(name)
            if path.suffix.lower() == ".pdf":
                # Open file-backed and visit a bounded range; do not hold several books in RAM or reread their bytes.
                with pymupdf.open(path) as document:
                    total = len(document)
                    batch = 1 if priority else OCR_PAGE_BATCH
                    end = min(start + batch, total)
                    blocks = list(ocr(pdf_visual_pages(document, start, end), compress=False))
            else:
                blocks = list(ocr(visual_pages(path, path.read_bytes())))
                end = total = 1  # photos and slide decks are scheduled as single units
            if signature(path) != signatures[name]:
                raise ValueError("source_changed")
        except errors as error:
            failure = "source_changed" if error.args == ("source_changed",) else type(error).__name__
            with db:
                db.execute("UPDATE progressive_sources SET ocr_error=? WHERE path=?", (failure, name))
            continue
        with db:
            for locator, text in blocks:
                if not text:
                    continue
                identity = evidence_id(root, path, digest, locator)
                native = db.execute(f"SELECT e.rowid, e.text, {embedding_text(db)} AS embedded FROM progressive_passages p "
                                    "JOIN evidence e ON e.rowid=p.fts WHERE p.id=?", (identity,)).fetchone()
                if native is None:
                    add_passage(db, identity, name, locator, digest, text)
                elif " ".join(text.split()) not in " ".join(native["text"].split()):
                    db.execute("UPDATE evidence SET text=? WHERE rowid=?",
                               (native["text"] + "\n" + text, native["rowid"]))
                    if input_full is None or not input_full(native["embedded"]):
                        db.execute("DELETE FROM progressive_vectors WHERE id=?", (identity,))
            attempted += len(blocks)
            db.execute("INSERT OR REPLACE INTO progressive_ocr VALUES (?, ?, ?, ?)", (name, end, total, attempted))
            db.execute("UPDATE progressive_sources SET ocr_done=?, ocr_error=NULL WHERE path=?", (end == total, name))
        pages += len(blocks)
        examined += end - start
        if end < total:
            queue.append((name, digest, end, attempted))
        else:
            completed += 1
        if after_checkpoint is not None:
            after_checkpoint()
    return completed, pages


def input_limit(model_path):
    """text -> True when BGE's 512-token input is already full. The model truncates there, so text appended after a
    whitespace break leaves the vector byte-identical (Marrowfen: 757 of 1,344 OCR pages were recomputed for nothing)."""
    try:
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(str(Path(model_path) / "tokenizer.json"))
    except Exception:  # tokenizers raises a bare Exception; without it every OCR change re-embeds, as before
        return None
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return lambda text: len(tokenizer.encode(" ".join(text.split())).ids) >= MAX_TOKENS


def load_model(path, *, ingestion=False):
    try:
        from fastembed import TextEmbedding
    except ImportError:
        raise ValueError("Install FastEmbed in the progressive ingest environment.") from None
    # Three threads improved Pi ingestion while leaving a core for foreground work. Only the
    # dedicated scope gets the extra thread. Its CPU weight is lower than the dashboard's.
    default_threads = 3 if ingestion and os.getenv("ME4_INGEST_SCOPE") == "1" else 2
    override = os.getenv("ME4_BGE_THREADS", "").strip()
    threads = int(override) if override.isdigit() and 1 <= int(override) <= 8 else default_threads
    return TextEmbedding(
        model_name=MODEL, threads=threads, providers=["CPUExecutionProvider"],
        specific_model_path=str(path), local_files_only=True,
    )


def enrich_bge(db, model_path, *, first_batch=False, max_batches=None, get_model=None):
    count, after, batches = 0, 0, 0
    model = None
    while window := db.execute(
        f"SELECT p.fts, e.id, {embedding_text(db)} AS text FROM progressive_passages p "
        "JOIN evidence e ON e.rowid=p.fts LEFT JOIN progressive_vectors v ON p.id=v.id "
        "WHERE p.fts>? AND v.id IS NULL AND p.embed ORDER BY p.fts LIMIT ?", (after, LENGTH_WINDOW)
    ).fetchall():
        if model is None:
            import numpy as np

            model = get_model() if get_model is not None else load_model(model_path)
        # Fixed blocks of the index order: a long early passage waits for its own block only, even when the caller
        # takes one batch at a time and shorter passages keep arriving.
        block = (window[0]["fts"] - 1) // LENGTH_WINDOW
        window = [row for row in window if (row["fts"] - 1) // LENGTH_WINDOW == block]
        ordered = sorted(((row, " ".join(row["text"].split())) for row in window),
                         key=lambda item: min(len(item[1]), MAX_INPUT_CHARS))
        for start in range(0, len(ordered), BATCH_SIZE):
            rows = ordered[start:start + BATCH_SIZE]
            vectors = np.asarray(list(model.passage_embed(
                [text for _, text in rows], batch_size=BATCH_SIZE,
            )), dtype="<f4")
            if vectors.shape != (len(rows), DIMENSIONS) or not np.isfinite(vectors).all():
                raise ValueError("BGE returned invalid passage vectors.")
            with db:
                db.executemany("INSERT INTO progressive_vectors VALUES (?, ?)", (
                    (row["id"], vector.tobytes()) for (row, _), vector in zip(rows, vectors, strict=True)
                ))
                db.execute("INSERT INTO progressive_progress VALUES ('vector_revision', 1) "
                           "ON CONFLICT(key) DO UPDATE SET value=value+1")
            count += len(rows)
            batches += 1
            if first_batch or batches == max_batches:
                return count
        after = max(row["fts"] for row in window)
    return count


def status(db, *, visual_hints=True):
    if not enabled(db):
        raise ValueError("No progressive index. Run ingest --progressive first.")
    files, pending = db.execute(
        "SELECT count(*), count(*) FILTER (WHERE ocr_done=0) FROM progressive_sources",
    ).fetchone()
    side = table_exists(db, "progressive_passages")
    flagged = side and "embed" in {row[1] for row in db.execute("PRAGMA table_info(progressive_passages)")}
    passages, embeddable = db.execute(
        "SELECT count(*), " + ("coalesce(sum(embed), 0)" if flagged else f"count(*) FILTER (WHERE NOT {TABLE_ROWS})")
        + " FROM progressive_passages").fetchone() if side else (
        (count := db.execute("SELECT count(*) FROM evidence").fetchone()[0]), count)
    vectors = db.execute("SELECT count(*) FROM progressive_vectors").fetchone()[0]
    progress = dict(db.execute("SELECT key, value FROM progressive_progress")) if table_exists(
        db, "progressive_progress") else {}
    ocr = None
    if table_exists(db, "progressive_ocr"):
        examined, attempted = db.execute("SELECT coalesce(sum(examined), 0), "
                                         "coalesce(sum(attempted), 0) FROM progressive_ocr").fetchone()
        ocr = {"examined": examined, "attempted": attempted}
    native_total = progress.get("native_total", files)
    native_pending = max(0, native_total - progress.get("native_done", native_total))
    failures = [dict(row) for row in db.execute(
        "SELECT path, native_error, ocr_error FROM progressive_sources "
        "WHERE native_error IS NOT NULL OR ocr_error IS NOT NULL ORDER BY path",
    )]
    visual_count = (db.execute("SELECT count(*) FROM progressive_visual_hints").fetchone()[0]
                    if visual_hints and table_exists(db, "progressive_visual_hints") else 0)
    if native_pending:
        state = "indexing"  # native text is still arriving: a missing answer may simply not be indexed yet
    elif failures:
        state = "incomplete"
    elif pending or vectors < embeddable:
        state = "enriching"
    else:
        state = "ready" if passages or visual_count else "empty"
    return {"state": state, "files": files, "ocr_pending": pending, "passages": passages,
            "vectors": vectors, "embeddable": embeddable, "failures": failures, "native_total": native_total,
            "native_pending": native_pending, "visual_pages": visual_count, "ocr": ocr}


def dense_ready(index):
    """Hybrid search can use committed vectors; FTS5 still searches every published passage."""
    return bool(index["vectors"] or index.get("visual_pages"))


PACKAGE_FORMAT = "swift-knowledge-1"
PACKAGE_SCHEMA = (
    "CREATE TABLE package_config (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE package_ocr (digest TEXT NOT NULL, locator TEXT NOT NULL, text TEXT NOT NULL, "
    "PRIMARY KEY (digest, locator))",
    "CREATE TABLE package_vectors (digest TEXT NOT NULL, locator TEXT NOT NULL, text_sha BLOB NOT NULL, "
    "vector BLOB NOT NULL, PRIMARY KEY (digest, locator, text_sha))")


class _Seed:
    """What adoption reads, from a whole progressive index or a compact knowledge package."""

    def __init__(self, conn):
        self.conn = conn
        self.package = table_exists(conn, "package_config")
        if self.package:
            self.config = dict(conn.execute("SELECT key, value FROM package_config"))
            if self.config.get("format") != PACKAGE_FORMAT:
                raise ValueError("unknown package format")
            self.ocr_digests = {row[0] for row in conn.execute("SELECT DISTINCT digest FROM package_ocr")}
        else:
            if not enabled(conn) or not table_exists(conn, "progressive_passages"):
                raise ValueError("not a progressive index")
            self.config = dict(conn.execute("SELECT key, value FROM progressive_config"))
            self.paths = {row[1]: row[0] for row in conn.execute(
                "SELECT path, digest FROM progressive_sources WHERE ocr_done=1 AND ocr_error IS NULL "
                "AND native_error IS NULL AND digest IS NOT NULL")}
            self.ocr_digests = set(self.paths)

    def ocr(self, digest):
        if self.package:
            return dict(self.conn.execute("SELECT locator, text FROM package_ocr WHERE digest=?", (digest,)))
        return dict(self.conn.execute("SELECT e.locator, e.text FROM evidence e WHERE e.rowid IN "
                                      "(SELECT fts FROM progressive_passages WHERE path=?)", (self.paths[digest],)))

    def vectors(self):
        if self.package:
            return {(d, loc, sha): vector for d, loc, sha, vector in self.conn.execute(
                "SELECT digest, locator, text_sha, vector FROM package_vectors")}
        return {(d, loc, sha256(text.encode()).digest()): vector for d, loc, text, vector in self.conn.execute(
            f"SELECT s.digest, p.locator, {embedding_text(self.conn)}, v.vector FROM progressive_vectors v "
            "JOIN progressive_passages p ON p.id=v.id JOIN evidence e ON e.rowid=p.fts "
            "JOIN progressive_sources s ON s.path=p.path")}

    def visual_hints(self):
        if self.package:
            if table_exists(self.conn, "package_visual_hints"):
                yield from self.conn.execute("SELECT digest, locator, description, vector FROM package_visual_hints")
        elif table_exists(self.conn, "progressive_visual_hints"):
            yield from self.conn.execute(
                "SELECT p.digest, p.locator, h.description, h.vector FROM progressive_visual_pages p "
                "JOIN progressive_visual_hints h USING (id) JOIN progressive_sources s USING (path, digest)")


def valid_vector(vector):
    import numpy as np

    return (isinstance(vector, bytes) and len(vector) == DIMENSIONS * 4
            and np.isfinite(np.frombuffer(vector, dtype="<f4")).all())


def adopt_visual_hints(db, seed, root):
    from pptx.exc import PackageNotFoundError

    by_digest = {}
    try:
        for digest, locator, description, vector in seed.visual_hints():
            if isinstance(locator, str) and isinstance(description, str) and description.strip() and valid_vector(vector):
                by_digest.setdefault(digest, []).append((locator, description, vector))
    except sqlite3.Error:
        return  # optional section in an older or damaged package
    if not by_digest:
        return
    pages, hints = [], []
    for name, digest in db.execute("SELECT path, digest FROM progressive_sources WHERE native_error IS NULL"):
        path = Path(name)
        suffix = path.suffix.lower()
        unit = "image" if suffix in IMAGE_SUFFIXES else {".pdf": "page", ".pptx": "slide"}.get(suffix)
        if not unit or digest not in by_digest or not path.is_relative_to(root) or path.resolve() != path:
            continue
        try:
            data = path.read_bytes()
            if sha256(data).hexdigest() != digest:
                continue
            if unit == "image":
                image_size(data)
                count = 1
            else:
                count = visual_page_count(path, data)
        except (OSError, ValueError, RuntimeError, BadZipFile, PackageNotFoundError):
            continue
        for locator, description, vector in by_digest[digest]:
            match = re.fullmatch(rf"{unit} ([1-9][0-9]{{0,8}})", locator)
            if (unit == "image" and locator == "image") or (match and int(match[1]) <= count):
                identity = evidence_id(root, path, digest, locator)
                pages.append((identity, name, locator, digest))
                hints.append((identity, description, vector))
    if pages:
        with db:
            store_visual_hints(db, pages, hints, overwrite=False)


def open_seed(path):
    seed = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    seed.execute("PRAGMA trusted_schema=OFF")  # an uploaded package is data: no triggers, views or functions
    if seed.execute("SELECT count(*) FROM sqlite_master WHERE type IN ('trigger', 'view')").fetchone()[0]:
        seed.close()
        raise ValueError("a seed must not contain triggers or views")
    return seed


def adopt_enrichment(db, seed_path):
    """Reuse OCR and vectors from another progressive index (the upload in use) or a knowledge package built
    elsewhere with the same OCR and model assets, for files with the same content digest.

    Native text is always extracted here, so only work that is expensive and deterministic for the same bytes and
    assets is adopted: a file's OCR when every seed passage of that file starts with the locally extracted native
    text, and a vector only for a passage whose text is byte-identical. Returns (ocr_files, vectors) adopted."""
    seed_path = Path(seed_path)
    if not seed_path.is_file() or seed_path.resolve() == Path(db.execute("PRAGMA database_list").fetchone()[2]).resolve():
        return 0, 0
    try:
        conn = open_seed(seed_path)
    except (sqlite3.Error, ValueError):
        return 0, 0
    with closing(conn):
        try:
            seed = _Seed(conn)
        except (sqlite3.Error, ValueError):
            return 0, 0
        mine = dict(db.execute("SELECT key, value FROM progressive_config"))
        if any(mine.get(key) != seed.config.get(key) for key in ("version", "ocr", "model")):
            return 0, 0  # different OCR or embedding assets: nothing is comparable
        try:
            seed_vectors = seed.vectors()
        except sqlite3.Error:
            return 0, 0
        root = Path(mine["root"])
        ocr_files = 0
        pending = db.execute("SELECT path, digest FROM progressive_sources WHERE ocr_done=0 AND native_error IS NULL"
                             ).fetchall()
        for name, digest in pending:
            if digest not in seed.ocr_digests:
                continue
            local = {row[0]: (row[1], row[2], row[3]) for row in db.execute(
                "SELECT e.locator, e.rowid, e.text, e.id FROM evidence e WHERE e.rowid IN "
                "(SELECT fts FROM progressive_passages WHERE path=?)", (name,))}
            try:
                seeded = seed.ocr(digest)
            except sqlite3.Error:
                continue  # invalid package data cannot prevent Pi-native processing
            if not seeded:  # an empty seed result proves nothing: earlier releases left some images unread (greyscale
                continue    # scans before 1.3.9), and reusing that would keep this file textless forever
            if any(not isinstance(locator, str) or not isinstance(text, str) for locator, text in seeded.items()):
                continue
            if any(locator not in seeded or not seeded[locator].startswith(text)
                   for locator, (_, text, _) in local.items()):
                continue  # the seed's native text differs from this extraction: do the OCR here
            with db:
                for locator, text in seeded.items():
                    if locator in local:
                        if text != local[locator][1]:
                            db.execute("UPDATE evidence SET text=? WHERE rowid=?", (text, local[locator][0]))
                            db.execute("DELETE FROM progressive_vectors WHERE id=?", (local[locator][2],))
                    else:
                        add_passage(db, evidence_id(root, Path(name), digest, locator), name, locator, digest, text)
                db.execute("UPDATE progressive_sources SET ocr_done=1, ocr_error=NULL WHERE path=?", (name,))
            ocr_files += 1
        # Vectors: matched by content (digest, locator, exact text), so renamed or moved files reuse them too.
        adopt_visual_hints(db, seed, root)
        if not seed.package and table_exists(conn, "visual_caption_cache"):
            from .visual_captions import adopt_cache

            adopt_cache(db, conn)
        if not seed_vectors:
            return ocr_files, 0
        missing = db.execute(f"SELECT p.id, s.digest, p.locator, {embedding_text(db)} FROM progressive_passages p "
                             "JOIN evidence e ON e.rowid=p.fts JOIN progressive_sources s ON s.path=p.path "
                             "LEFT JOIN progressive_vectors v ON v.id=p.id WHERE v.id IS NULL AND s.ocr_done=1 "
                             "AND p.embed").fetchall()
        found = [(row[0], vector) for row in missing if (vector := seed_vectors.get(
            (row[1], row[2], sha256(row[3].encode()).digest()))) is not None
                 and valid_vector(vector)]
        with db:
            db.executemany("INSERT INTO progressive_vectors VALUES (?, ?)", found)
            if found:
                db.execute("INSERT INTO progressive_progress VALUES ('vector_revision', 1) "
                           "ON CONFLICT(key) DO UPDATE SET value=value+1")
        return ocr_files, len(found)


def export_package(db_path, out_path):
    """A compact knowledge package from a finished progressive index: the OCR'd passages of visual files and every
    passage vector, keyed by content. Native text, tables and FTS5 are not included: the importer extracts them from
    the originals itself. Returns its counts and size."""
    out_path = Path(out_path)
    if out_path.exists():
        raise ValueError(f"{out_path} already exists.")
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db, \
            closing(sqlite3.connect(out_path)) as out:
        db.row_factory = sqlite3.Row
        index = status(db)
        if index["state"] not in {"ready", "incomplete"} or index["ocr_pending"] or index["vectors"] < index["embeddable"]:
            raise ValueError("Finish OCR and BGE before exporting a package.")
        with out:
            for statement in PACKAGE_SCHEMA:
                out.execute(statement)
            config = dict(db.execute("SELECT key, value FROM progressive_config"))
            out.executemany("INSERT INTO package_config VALUES (?, ?)",
                            [("format", PACKAGE_FORMAT)] + [(k, config[k]) for k in ("version", "ocr", "model")])
            visual = [row for row in db.execute("SELECT path, digest FROM progressive_sources WHERE ocr_done=1 "
                                                "AND ocr_error IS NULL AND native_error IS NULL")
                      if Path(row["path"]).suffix.lower() in VISION_SUFFIXES]
            for row in visual:
                out.executemany("INSERT OR IGNORE INTO package_ocr VALUES (?, ?, ?)", (
                    (row["digest"], passage["locator"], passage["text"]) for passage in db.execute(
                        "SELECT e.locator, e.text FROM evidence e WHERE e.rowid IN "
                        "(SELECT fts FROM progressive_passages WHERE path=?)", (row["path"],))))
            out.executemany("INSERT OR IGNORE INTO package_vectors VALUES (?, ?, ?, ?)", (
                (row["digest"], row["locator"], sha256(row["text"].encode()).digest(), row["vector"])
                for row in db.execute(
                    f"SELECT s.digest, p.locator, {embedding_text(db)} AS text, v.vector FROM progressive_vectors v "
                    "JOIN progressive_passages p ON p.id=v.id JOIN evidence e ON e.rowid=p.fts "
                    "JOIN progressive_sources s ON s.path=p.path")))
            if table_exists(db, "progressive_visual_hints"):
                out.execute("CREATE TABLE package_visual_hints (digest TEXT, locator TEXT, description TEXT, "
                            "vector BLOB, PRIMARY KEY (digest, locator))")
                out.executemany("INSERT OR IGNORE INTO package_visual_hints VALUES (?, ?, ?, ?)",
                                _Seed(db).visual_hints())
        out.execute("VACUUM")
        counts = {"ocr_files": len(visual),
                  "ocr_passages": out.execute("SELECT count(*) FROM package_ocr").fetchone()[0],
                  "vectors": out.execute("SELECT count(*) FROM package_vectors").fetchone()[0]}
    return counts | {"bytes": out_path.stat().st_size}


def ingest(db_path, root, tessdata, model_path, seed=None, include=None):
    """include(path) -> bool, when given, limits which files under root are indexed (others count as absent)."""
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
        reused, indexed = publish_native(db, root, settings, include)
        native_s = monotonic() - started
        adopted_ocr = adopted_vectors = 0
        for source in ([seed] if isinstance(seed, (str, Path)) else seed or []):
            ocr_files, vectors = adopt_enrichment(db, source)
            adopted_ocr, adopted_vectors = adopted_ocr + ocr_files, adopted_vectors + vectors
        prior = status(db)
        embedded, bge_s, model = 0, 0.0, None

        def get_model():
            nonlocal model
            if model is None:
                model = load_model(model_path, ingestion=True)
            return model

        def embed(**kwargs):
            nonlocal embedded, bge_s
            started = monotonic()
            embedded += enrich_bge(db, model_path, get_model=get_model, **kwargs)
            bge_s += monotonic() - started

        embed(first_batch=True)
        priority_started = monotonic()
        input_full = input_limit(model_path)
        early_files, early_pages = enrich_ocr(db, root, tessdata, priority=True, input_full=input_full)
        priority_s = monotonic() - priority_started
        embed(max_batches=NATIVE_BGE_HEAD_START)
        progress = status(db)
        share = progress["vectors"] < progress["embeddable"]
        ocr_started = monotonic()
        bge_before_ocr = bge_s
        # One worker alternates committed ranges. Bulk native vectors cannot delay all remaining OCR.
        ocr_done, ocr_pages = enrich_ocr(db, root, tessdata, input_full=input_full,
                                          after_checkpoint=(lambda: embed(first_batch=True)) if share else None)
        ocr_s = monotonic() - ocr_started - (bge_s - bge_before_ocr)
        embed()
        return status(db) | {"native_reused": reused, "native_processed": indexed,
                             "ocr_files_processed": early_files + ocr_done, "ocr_pages_processed": early_pages + ocr_pages,
                             "priority_ocr_files": early_files, "priority_ocr_pages": early_pages,
                             "vectors_reused": prior["vectors"], "vectors_processed": embedded,
                             "seed_ocr_files": adopted_ocr, "seed_vectors": adopted_vectors,
                             "stage_seconds": {"native": round(native_s, 1), "ocr": round(priority_s + ocr_s, 1),
                                               "ocr_priority": round(priority_s, 1),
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


def store_visual_hints(db, pages, hints, *, overwrite):
    db.execute("CREATE TABLE IF NOT EXISTS progressive_visual_pages (id TEXT PRIMARY KEY, "
               "path TEXT NOT NULL, locator TEXT NOT NULL, digest TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS progressive_visual_hints (id TEXT PRIMARY KEY "
               "REFERENCES progressive_visual_pages(id), description TEXT NOT NULL, vector BLOB NOT NULL)")
    db.executemany("INSERT OR IGNORE INTO progressive_visual_pages VALUES (?, ?, ?, ?)", pages)
    conflict = "DO UPDATE SET description=excluded.description, vector=excluded.vector" if overwrite else "DO NOTHING"
    hints = list(hints)
    existed = table_exists(db, "progressive_visual_fts")
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS progressive_visual_fts "
               "USING fts5(description, tokenize='porter')")
    db.executemany(f"INSERT INTO progressive_visual_hints VALUES (?, ?, ?) ON CONFLICT(id) {conflict}", hints)
    if existed:
        db.executemany("INSERT OR REPLACE INTO progressive_visual_fts(rowid, description) "
                       "SELECT rowid, description FROM progressive_visual_hints WHERE id=?",
                       ((identity,) for identity, _, _ in hints))
    else:  # backfill old caption stores on the next import
        db.execute("INSERT INTO progressive_visual_fts(rowid, description) "
                   "SELECT rowid, description FROM progressive_visual_hints")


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
            store_visual_hints(db, pages.values(), (
                (identity, description, vector.tobytes())
                for identity, description, vector in zip(pages, descriptions, vectors, strict=True)
            ), overwrite=True)
    return {"visual_hints_imported": len(pages)}


# Pi-scale corpora hold ~70k passages: reading every vector and passage text per question cost a full scan of the
# 800 MB FTS5 content. The matrix is kept per database and reloaded only when its vector rows change.
_MATRICES = {}
_MATRICES_LOCK = threading.Lock()


def vector_matrix(db, visual_hints):
    import numpy as np

    hints = visual_hints and table_exists(db, "progressive_visual_hints")
    def version(table):  # changes whenever a row is added or removed; the end IDs are content hashes
        return tuple(db.execute(f"SELECT count(*), coalesce(sum(rowid), 0), (SELECT id FROM {table} ORDER BY rowid "
                                f"LIMIT 1), (SELECT id FROM {table} ORDER BY rowid DESC LIMIT 1) FROM {table}").fetchone())

    path = db.execute("PRAGMA database_list").fetchone()[2]
    revision = (db.execute("SELECT value FROM progressive_progress WHERE key='vector_revision'").fetchone()
                if table_exists(db, "progressive_progress") else None)
    identity = (path, hints, revision[0] if revision else 0, version("progressive_vectors"),
                version("progressive_visual_hints") if hints else None)
    with _MATRICES_LOCK:
        cached = _MATRICES.get(identity[:2]) if path else None
        if cached and cached[0] == identity:
            return cached[1], cached[2]
    ids, blobs, hint_rows = [], [], {}
    for row in db.execute("SELECT id, vector FROM progressive_vectors ORDER BY rowid"):
        ids.append(row[0])
        blobs.append(row[1])
    if hints:
        for row in db.execute(
                "SELECT p.*, h.vector FROM progressive_visual_pages p JOIN progressive_visual_hints h USING (id) "
                "JOIN progressive_sources s ON p.path=s.path AND p.digest=s.digest ORDER BY h.rowid"):
            ids.append(("hint", len(ids)))
            blobs.append(row["vector"])
            hint_rows[ids[-1]] = {key: row[key] for key in row.keys() if key != "vector"}
    matrix = (np.frombuffer(b"".join(blobs), dtype="<f4").reshape(len(blobs), DIMENSIONS)
              if blobs else np.zeros((0, DIMENSIONS), dtype="<f4"))
    if path:  # an in-memory database is never cached
        with _MATRICES_LOCK:
            _MATRICES[identity[:2]] = (identity, (ids, hint_rows), matrix)
    return (ids, hint_rows), matrix


def passages_by_id(db, identities):
    if not identities:
        return {}
    marks = ",".join("?" * len(identities))
    if table_exists(db, "progressive_passages"):
        sql = f"SELECT * FROM evidence WHERE rowid IN (SELECT fts FROM progressive_passages WHERE id IN ({marks}))"
    else:  # an index from before the side table: one scan
        sql = f"SELECT * FROM evidence WHERE id IN ({marks})"
    return {row["id"]: dict(row) for row in db.execute(sql, list(identities))}


REFERENCE_QUERY = re.compile(r"\b(?:authori[sz]ation|reference|connects? the records|linked records)\b", re.I)
REFERENCE_CODE = re.compile(r"\b[A-Z]{2,12}-[0-9]{2,12}\b")


def linked_passage(db, question, ranked):
    """Follow one exact identifier from an anchored passage to a different file."""
    if not ranked or not REFERENCE_QUERY.search(question):
        return None
    anchor = ranked[0]
    mentioned = set(REFERENCE_CODE.findall(question.upper()))
    codes = set(REFERENCE_CODE.findall(anchor["text"].upper()))
    if not mentioned.intersection(codes):
        return None
    candidates = codes - mentioned
    if len(candidates) != 1:
        return None
    code = candidates.pop()
    rows = db.execute("SELECT * FROM evidence WHERE evidence MATCH ? ORDER BY bm25(evidence), rowid LIMIT 12",
                      (f'"{code}"',))
    exact = re.compile(rf"(?<![\w-]){re.escape(code)}(?![\w-])", re.I)
    for row in rows:
        if row["path"] != anchor["path"] and exact.search(row["text"]):
            return excerpt(dict(row))
    return None


# BGE v1.5's instruction for short retrieval queries (its model card; passages are embedded without one).
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
FUSION_DEPTH = 100  # candidates scored from each ranking
DENSE_WEIGHT = 0.5  # equal weight; untuned (held-out finance moved 54.6/53.0/48.9 at 0.4/0.5/0.6)


def unit_scores(ranking):
    """{id: score scaled to 0..1 within this ranking} for [(row, score)] (min-max normalisation)."""
    if not ranking:
        return {}
    low, high = min(score for _, score in ranking), max(score for _, score in ranking)
    return {row["id"]: (score - low) / (high - low) if high > low else 1.0 for row, score in ranking}


PROXIMITY_WINDOW = 40  # tokens: about one sentence pair
PROXIMITY_WEIGHT = 0.4  # selected on the hash "sel" half of 533 HR/CS dev questions, confirmed on the other half
PROXIMITY_TOKEN = re.compile(r"[^\W_]+")


def proximity_enabled():
    """Opt-in (ME4_PROXIMITY=1): add a term-proximity and adjacent-pair bonus to fused hybrid scores. Not promoted."""
    return os.getenv("ME4_PROXIMITY") == "1"


def _stem(token):
    for suffix in ("ies", "es", "s"):
        if len(token) > 4 and token.endswith(suffix):
            return token[:-len(suffix)] + ("y" if suffix == "ies" else "")
    return token


def proximity_bonus(terms, text, window=PROXIMITY_WINDOW):
    """Weighted (share of the asked terms inside the best `window`-token span of this passage) + (share of the
    question's adjacent term pairs printed adjacently). Pure text work on candidates already fetched; no index."""
    asked = set(terms)
    if not asked or not text:
        return 0.0
    tokens = [_stem(token) for token in PROXIMITY_TOKEN.findall(text.casefold())]
    positions = [(i, token) for i, token in enumerate(tokens) if token in asked]
    best, start, counts = 0, 0, {}
    for position, term in positions:
        counts[term] = counts.get(term, 0) + 1
        while position - positions[start][0] > window:
            dropped = positions[start][1]
            counts[dropped] -= 1
            if not counts[dropped]:
                del counts[dropped]
            start += 1
        best = max(best, len(counts))
    pairs = set(zip(terms, terms[1:]))
    adjacent = len(pairs & set(zip(tokens, tokens[1:]))) / len(pairs) if pairs else 0.0
    return PROXIMITY_WEIGHT * (best / len(asked) + adjacent)


def retrieve_dense(db, question, model_path, *, visual_hints=True, limit=6, partial=False):
    """Hybrid ranking: a convex combination of min-max-normalised BGE cosine and FTS5 bm25 over each ranking's top
    FUSION_DEPTH passages, then heading matches by reciprocal rank as in FTS-only retrieval. Score fusion keeps how
    far apart candidates are, which rank fusion discards (Bruch et al., ACM TOIS 2023). Held-out ViDoRe V3,
    2026-11-28, nDCG@10 against RRF over `limit` candidates without the instruction: pharmaceuticals 56.7 -> 58.9,
    finance 50.9 -> 53.0, energy (French pages, English questions) 25.2 -> 28.0; about 20 ms more per question."""
    model = indexed_model(db, model_path)
    import numpy as np

    (ids, hint_rows), vectors = vector_matrix(db, visual_hints)
    if not ids:
        return retrieve(db, question, limit)
    query = next(model.query_embed(QUERY_INSTRUCTION + question))
    if query.shape != (DIMENSIONS,) or not np.isfinite(query).all():
        raise ValueError("BGE returned an invalid query vector.")
    similarity = vectors @ query
    depth = max(FUSION_DEPTH, limit)
    hits = np.argsort(-similarity, kind="stable")[:depth]
    picked = [ids[i] for i in hits]
    text = passages_by_id(db, {identity for identity in picked if not isinstance(identity, tuple)}
                          | {hint_rows[identity]["id"] for identity in picked if isinstance(identity, tuple)})
    semantic = []
    for i, identity in zip(hits, picked):
        if isinstance(identity, tuple):  # only the hint vector participates; the text comes from the original
            row = hint_rows[identity]
            semantic.append((excerpt(row | {"text": text.get(row["id"], {}).get("text", "")}), float(similarity[i])))
        elif identity in text:
            semantic.append((excerpt(text[identity]), float(similarity[i])))
    tokens = question_tokens(question)
    lexical = lexical_scored(db, tokens, depth) if tokens else []
    dense_unit, lexical_unit = unit_scores(semantic), unit_scores(lexical)
    candidates = {}
    for row, _ in lexical + semantic:  # FTS5 first, so ties keep its order
        candidates.setdefault(row["id"], row)
    bonus = {}
    if tokens and proximity_enabled():
        full, terms = passages_by_id(db, set(candidates)), [_stem(token) for token in tokens]
        bonus = {identity: proximity_bonus(terms, full.get(identity, row)["text"]) for identity, row in candidates.items()}
    fused = sorted(candidates, key=lambda identity: -(DENSE_WEIGHT * dense_unit.get(identity, 0.0)
                                                      + (1 - DENSE_WEIGHT) * lexical_unit.get(identity, 0.0)
                                                      + bonus.get(identity, 0.0)))
    rows = [candidates[identity] for identity in fused[:limit]]
    if headed := (heading_matches(db, tokens, limit) if tokens else []):
        rows = fuse_headings(rows, headed, limit)
    if linked := linked_passage(db, question, rows):
        rows = [rows[0], linked, *(row for row in rows[1:] if row["id"] != linked["id"])]
    if partial and lexical:
        # Rows waiting for vectors must keep a path into the answer context. Reserve half the
        # budget for FTS5 while retaining the best hybrid hits for semantic-only questions.
        sparse = [row for row, _ in lexical[:limit // 2]]
        rows = list({row["id"]: row for row in (*rows[:limit - len(sparse)], *sparse, *rows)}.values())
    return rows[:limit]
