"""Per-file management for an existing progressive index."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import threading
from urllib.parse import unquote
from uuid import uuid4

from . import index, progressive


MAX_DOCUMENT_BYTES = 100 * 1024 * 1024


class DocumentManager:
    """Add or forget individual files while keeping the current index queryable."""

    def __init__(self, db_path, bge_model=None, tessdata=None, *, read_only=False):
        self.db_path = Path(db_path).resolve()
        self.bge_model = Path(bge_model).resolve() if bge_model else None
        self.tessdata = Path(tessdata).resolve() if tessdata else None
        self.read_only = read_only
        self._lock = threading.RLock()
        self._task = {"state": "idle", "operation": None, "name": None, "error": None}
        with closing(sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True, timeout=.3)) as db:
            if not progressive.enabled(db):
                raise ValueError("Document inventory requires a progressive index.")
            self.root = Path(dict(db.execute("SELECT key, value FROM progressive_config"))["root"]).resolve()

    def _begin(self, operation, name):
        with self._lock:
            if self._task["state"] in {"receiving", "running"}:
                raise RuntimeError("Another document operation is already running.")
            self._task = {"state": "receiving" if operation == "add" else "running",
                          "operation": operation, "name": name, "error": None}

    def _finish(self, state, error=None):
        with self._lock:
            self._task = self._task | {"state": state, "error": error}

    def _ingest(self):
        self._finish("running")
        try:
            result = progressive.ingest(self.db_path, self.root, self.tessdata, self.bge_model)
            self._finish("completed" if result["state"] in {"ready", "empty"} else "incomplete")
        except Exception as error:
            self._finish("failed", f"{type(error).__name__}: {error}")

    async def add(self, request):
        name = unquote(request.headers.get("X-Document-Name", ""))
        if (not name or name in {".", ".."} or "/" in name or "\\" in name or name.startswith(".")
                or Path(name).name != name or Path(name).suffix.lower() not in index.SUFFIXES):
            raise ValueError("Choose one supported document with a simple file name.")
        if request.content_length is not None and request.content_length > MAX_DOCUMENT_BYTES:
            raise ValueError("Documents must be 100 MiB or smaller.")
        if self.read_only or not self.bge_model or not self.tessdata:
            raise ValueError("Document additions are not enabled on this server.")
        self._begin("add", name)
        target = self.root / name
        temp = self.root / f".swift-{uuid4().hex}.tmp"
        size = 0
        try:
            with temp.open("xb") as output:
                async for chunk in request.content.iter_chunked(128 * 1024):
                    size += len(chunk)
                    if size > MAX_DOCUMENT_BYTES:
                        raise ValueError("Documents must be 100 MiB or smaller.")
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            if size == 0:
                raise ValueError("The selected document is empty.")
            # A hard link makes publication atomic and refuses to overwrite an existing source.
            os.link(temp, target)
            temp.unlink()
            thread = threading.Thread(target=self._ingest, name="document-ingest", daemon=True)
            thread.start()
        except BaseException as error:
            temp.unlink(missing_ok=True)
            self._finish("failed", str(error))
            raise
        return self.snapshot()

    def remove(self, name):
        if self.read_only:
            raise ValueError("Files in an archive are read-only.")
        relative = Path(name)
        if (not name or relative.is_absolute() or "\\" in name
                or relative.suffix.lower() not in index.SUFFIXES
                or any(part in {".", ".."} or part.startswith(".") for part in relative.parts)):
            raise ValueError("Choose one indexed document by file name.")
        source = self.root / relative
        try:
            resolved = source.resolve(strict=True)
        except OSError:
            raise FileNotFoundError("That indexed document is no longer available.") from None
        if (not resolved.is_relative_to(self.root) or not resolved.is_file()
                or any(part.is_symlink() for part in [source, *source.parents]
                       if part == self.root or part.is_relative_to(self.root))):
            raise FileNotFoundError("That indexed document is no longer available.")
        source = resolved
        self._begin("remove", name)
        trash = self.root / f".swift-remove-{uuid4().hex}.tmp"
        try:
            with progressive.writer(self.db_path) as db:
                source.rename(trash)
                row = db.execute("SELECT 1 FROM progressive_sources WHERE path=?", (str(source),)).fetchone()
                if row:
                    with db:
                        progressive.forget_source(db, str(source))
            trash.unlink()
            self._finish("completed")
            return self.snapshot()
        except BaseException as error:
            if trash.exists() and not source.exists():
                trash.rename(source)
            self._finish("failed", str(error))
            raise

    def snapshot(self):
        try:
            with closing(sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True, timeout=.3)) as db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN")
                state = progressive.status(db)
                rows = db.execute(
                    "SELECT s.path, s.ocr_done, s.native_error, s.ocr_error, "
                    "count(p.id) passages, coalesce(sum(p.embed),0) embeddable, count(v.id) vectors "
                    "FROM progressive_sources s LEFT JOIN progressive_passages p ON p.path=s.path "
                    "LEFT JOIN progressive_vectors v ON v.id=p.id GROUP BY s.path ORDER BY s.path").fetchall()
            files = []
            known = set()
            for row in rows:
                path = Path(row["path"])
                known.add(path)
                try:
                    size = path.stat().st_size
                except OSError:
                    size = None
                text_ready = bool(row["passages"] and not row["native_error"])
                hybrid_ready = bool(self.bge_model and text_ready and row["embeddable"]
                                    and row["ocr_done"] and not row["ocr_error"]
                                    and row["vectors"] >= row["embeddable"])
                if row["native_error"]:
                    label = "Error"
                elif row["ocr_error"]:
                    label = "Text ready · OCR error" if text_ready else "OCR error"
                elif not row["ocr_done"]:
                    label = "Text ready · OCR pending" if text_ready else "OCR pending"
                elif not text_ready:
                    label = "No searchable text"
                elif hybrid_ready:
                    label = "Hybrid ready"
                elif not row["embeddable"]:
                    label = "Text ready · no vector passages"
                elif not self.bge_model:
                    label = "Text ready · hybrid unavailable"
                else:
                    label = "Text ready · hybrid indexing"
                files.append({"name": path.relative_to(self.root).as_posix(), "size": size,
                              "passages": row["passages"], "vectors": row["vectors"],
                              "embeddable": row["embeddable"], "text_ready": text_ready,
                              "hybrid_ready": hybrid_ready, "status": label,
                              "error": row["native_error"] or row["ocr_error"]})
            if not self.read_only or state["native_pending"]:
                for path in index.input_files(self.root):
                    if path in known:
                        continue
                    try:
                        size = path.stat().st_size
                    except OSError:
                        continue
                    files.append({"name": path.relative_to(self.root).as_posix(), "size": size,
                                  "passages": 0, "vectors": 0, "embeddable": 0,
                                  "text_ready": False, "hybrid_ready": False,
                                  "status": "Not indexed", "error": None})
            files.sort(key=lambda file: file["name"].casefold())
            embeddable = state["embeddable"]
            hybrid_ready = bool(self.bge_model and state["state"] == "ready" and progressive.dense_ready(state))
            with self._lock:
                task = dict(self._task)
            return {"available": True, "can_add": not self.read_only and bool(self.bge_model and self.tessdata),
                    "can_remove": not self.read_only, "files": files,
                    "summary": {**state, "text_ready": state["passages"] > 0,
                                "hybrid_ready": hybrid_ready,
                                "native_done": max(0, state["native_total"] - state["native_pending"]),
                                "ocr_done": max(0, state["files"] - state["ocr_pending"]),
                                "vector_percent": 100 if not embeddable else min(
                                    100, round(100 * state["vectors"] / embeddable))},
                    "task": task}
        except (OSError, sqlite3.Error, ValueError) as error:
            return {"available": False, "error": str(error), "files": [], "task": dict(self._task)}
