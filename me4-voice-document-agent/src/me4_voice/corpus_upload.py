"""Authenticated browser ZIP intake backed by ME4's existing CLI stages."""

import asyncio
from collections import Counter
from contextlib import closing, suppress
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from urllib.parse import unquote
from uuid import uuid4

from aiohttp import web
from aiohttp.web_protocol import RequestPayloadError

from . import progressive, visual_captions, zip_intake


def save(path, value):
    pending = path.with_suffix(".tmp")
    with pending.open("w") as output:
        json.dump(value, output)
        output.flush()
        os.fsync(output.fileno())
    pending.replace(path)
    sync_directory(path.parent)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def load(path):
    return json.loads(path.read_text()) if path.is_file() else None


def file_sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def trusted_package(digest):
    approved = os.environ.get("ME4_TRUSTED_KNOWLEDGE_SHA256", "").strip().lower()
    return bool(digest and re.fullmatch(r"[0-9a-f]{64}", approved) and digest == approved)


def coverage(db_path, *, model_digest=None):
    if not db_path.is_file():
        return None
    try:
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=.3)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            if not progressive.enabled(db):
                return None
            if model_digest is not None and not db.execute(
                "SELECT 1 FROM progressive_config WHERE key='model' AND value=?", (model_digest,),
            ).fetchone():
                return None
            status = progressive.status(db)
            status["indexed_files"] = db.execute(
                "SELECT count(*) FROM progressive_sources WHERE native_error IS NULL").fetchone()[0]
            return status
    except sqlite3.Error:
        # A newly created database may still be publishing its first transaction.
        return None


# The native extraction recipe. Bump it when extraction changes so an identical ZIP is indexed again, once.
EXTRACTION = "2026-12-04-xlsx-formulas-docx-tables"

# Pi 2026-11-27: the import ran as the dashboard's child, so its page cache (929 MiB) counted against the dashboard's
# MemoryHigh and throttled conversation for the whole import (1,047 high events). With ME4_INGEST_SCOPE=1 each stage
# runs in its own transient systemd scope: its memory is bounded and charged there, and CPU and IO yield to voice.
INGEST_SCOPE = ("MemoryHigh=1G", "MemoryMax=1536M", "CPUWeight=20", "IOWeight=20")


def stage_prefix(name):
    if os.environ.get("ME4_INGEST_SCOPE") != "1":
        return ()
    systemd_run = shutil.which("systemd-run")
    if systemd_run is None:
        raise ValueError("ME4_INGEST_SCOPE=1 needs systemd-run.")
    return (systemd_run, "--user", "--scope", "--quiet", "--collect", f"--unit=me4-ingest-{name[:12]}-{uuid4().hex[:6]}",
            *(f"--property={setting}" for setting in INGEST_SCOPE))


class CorpusUpload:
    def __init__(self, root, baseline_db, tessdata, bge_model):
        self.root = root.resolve()
        self.baseline_db = baseline_db
        self.tessdata = tessdata.resolve(strict=True)
        self.bge_model = bge_model.resolve(strict=True)
        self.record = None
        self.active = None
        self.task = None

    @property
    def active_db(self):
        return self.root / self.active["id"] / "documents.sqlite" if self.active else self.baseline_db

    @property
    def caption_budget(self):
        return visual_captions.upload_budget()

    def update(self, phase, error=None):
        record = self.record | {"phase": phase, "error": error}
        save(self.root / "upload.json", record)
        self.record = record

    async def lifecycle(self, app):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.stat().st_mode & 0o077:
            raise ValueError("The ZIP upload directory must be owner-only.")
        with (self.root / "upload.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.record = load(self.root / "upload.json")
            self.active = load(self.root / "active.json")
            if self.record and self.record["phase"] in {"receiving", "extracting", "indexing"}:
                folder = self.root / self.record["id"]
                if (folder / "files.json").is_file():
                    # A start never resumes indexing by itself: on the Pi (2026-11-27) an unfinished 1,553-file
                    # import restarted its OCR and embedding on every service start. Resume continues from the
                    # saved checkpoints when the owner asks.
                    self.update("failed", "Import paused when Swift stopped. Resume to continue from the saved "
                                          "checkpoints.")
                elif (folder / "archive.zip").is_file():
                    self.begin(folder)  # extraction only: bounded, and it restarts from the archive
                else:
                    (folder / "archive.part").unlink(missing_ok=True)
                    self.update("failed", "Upload was interrupted. Choose the ZIP again.")
            try:
                yield
            finally:
                if self.task and not self.task.done():
                    self.task.cancel()
                    with suppress(asyncio.CancelledError):
                        await self.task

    def busy(self):
        return self.record and self.record["phase"] in {"receiving", "extracting", "indexing"}

    def reuse(self, digest, size, caption):
        if not self.active or not self.active.get("complete") or self.active.get("bytes") != size:
            return False
        if self.active.get("sha256") != digest:
            return False
        if self.active.get("extraction") != EXTRACTION:
            # Overnight 2026-12-04: after the PPTX chart reader shipped, re-uploading the same demo ZIP was reused in
            # 1.8 s and kept the old slide text, so the chart answer stayed unavailable. A newer extractor re-indexes.
            return False
        if caption and "visual" not in self.active:
            return False
        if package_digest := self.active.get("package_sha256"):
            if trusted_package(package_digest) != (self.active["package"] == "approved"):
                return False
        # A model switch keeps the old corpus searchable, but an explicit upload
        # must build the new index with the currently configured model.
        model_digest = progressive.asset_digest(self.bge_model, progressive.MODEL_FILES)
        snapshot = coverage(self.active_db, model_digest=model_digest)
        return bool(snapshot and snapshot["state"] == "ready" and not snapshot["failures"]
                    and (snapshot["passages"] or snapshot["visual_pages"]))

    async def receive(self, request):
        if self.busy():
            return web.json_response({"error": "Wait for the current ZIP import to finish."}, status=409)
        if request.content_type != "application/zip" or request.headers.get("Content-Encoding", "identity") != "identity":
            return web.json_response({"error": "Choose a ZIP file."}, status=415)
        caption = request.headers.get("X-ME4-Visual-Captions") == "1"
        if caption and not self.caption_budget:
            return web.json_response({"error": "Cloud visual indexing is unavailable on this Swift."}, status=403)
        name = unquote(request.headers.get("X-ME4-Filename", ""))
        if (not name.lower().endswith(".zip") or len(name) > 255 or "/" in name or "\\" in name
                or any(ord(char) < 32 for char in name)):
            return web.json_response({"error": "Choose a file with a .zip extension."}, status=400)
        size = request.content_length
        if not size or size > zip_intake.MAX_ARCHIVE:
            return web.json_response({"error": "Use a nonempty ZIP up to 2 GiB."}, status=413)
        if shutil.disk_usage(self.root).free < size + zip_intake.DISK_RESERVE:
            return web.json_response({"error": "The Pi does not have enough space to receive this ZIP."}, status=507)
        identity = uuid4().hex
        folder = self.root / identity
        folder.mkdir(mode=0o700)
        self.record = {"id": identity, "name": name, "bytes": size, "caption_requested": caption}
        self.update("receiving")
        part = folder / "archive.part"
        try:
            received = 0
            digest = hashlib.sha256()
            with part.open("xb") as output:
                async with asyncio.timeout(900):
                    async for chunk in request.content.iter_chunked(zip_intake.CHUNK_SIZE):
                        received += len(chunk)
                        if received > size:
                            raise ValueError("Upload exceeded its declared size.")
                        digest.update(chunk)
                        await asyncio.to_thread(output.write, chunk)
                await asyncio.to_thread(output.flush)
                await asyncio.to_thread(os.fsync, output.fileno())
            if received != size:
                raise ValueError("The ZIP transfer was incomplete.")
            checksum = digest.hexdigest()
            if await asyncio.to_thread(self.reuse, checksum, size, caption):
                part.unlink()
                folder.rmdir()
                self.record = self.active | {"name": name, "reused": True}
                self.update("complete")
                return web.json_response({"id": self.record["id"], "reused": True}, status=202)
            self.record["sha256"] = checksum
            self.record["extraction"] = EXTRACTION
            self.update("receiving")
            part.rename(folder / "archive.zip")
            await asyncio.to_thread(sync_directory, folder)
        except (OSError, ValueError, RequestPayloadError, asyncio.TimeoutError, asyncio.CancelledError) as error:
            part.unlink(missing_ok=True)
            self.update("failed", "Upload was interrupted or storage was unavailable. Choose the ZIP again.")
            if isinstance(error, asyncio.CancelledError):
                raise
            return web.json_response({"error": self.record["error"]}, status=400)
        self.begin(folder)
        return web.json_response({"id": identity}, status=202)

    def begin(self, folder):
        self.update("indexing" if (folder / "files.json").is_file() else "extracting")
        self.task = asyncio.create_task(self.process(folder))

    async def retry(self, request):
        if not self.record or self.busy():
            return web.json_response({"error": "There is no stopped import to resume."}, status=409)
        folder = self.root / self.record["id"]
        if self.record["phase"] != "failed" or not (folder / "files.json").is_file():
            return web.json_response({"error": "Choose a ZIP again."}, status=409)
        self.begin(folder)
        return web.json_response({"id": self.record["id"]}, status=202)

    def publish(self, folder, snapshot):
        if (snapshot and (snapshot["passages"] or snapshot.get("visual_pages"))
                and (not self.active or self.active["id"] != folder.name)):
            active = {"id": folder.name, "name": self.record["name"]}
            save(self.root / "active.json", active)
            self.active = active

    async def run_stage(self, args, folder, *, indexing=False):
        process = await asyncio.create_subprocess_exec(*stage_prefix(folder.name), sys.executable, "-B", "-m", *args,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        output = asyncio.create_task(process.communicate())
        try:
            if indexing:
                while not output.done() and (not self.active or self.active["id"] != folder.name):
                    done, _ = await asyncio.wait((output,), timeout=.35)
                    if not done:
                        self.publish(folder, await asyncio.to_thread(coverage, folder / "documents.sqlite"))
            stdout, stderr = await asyncio.shield(output)
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
                await output
        if process.returncode:
            detail = stderr.decode(errors="replace").strip()
            if not indexing and detail.startswith("zip_intake: "):
                raise ValueError(detail.removeprefix("zip_intake: ")[:500])
            (folder / "stage-error.log").write_bytes(stderr)
            raise ValueError("Indexing stopped. Resume to continue from the saved checkpoints." if indexing else
                             "ZIP extraction stopped. Check the archive and try again.")
        return json.loads(stdout)

    async def process(self, folder):
        originals, db_path, report = folder / "originals", folder / "documents.sqlite", folder / "files.json"
        try:
            if not report.is_file():
                if originals.is_dir():
                    await asyncio.to_thread(shutil.rmtree, originals)
                (folder / zip_intake.PACKAGE_FILE).unlink(missing_ok=True)
                result = await self.run_stage(("me4_voice.zip_intake", str(folder / "archive.zip"), str(originals)), folder)
                save(report, result["files"])
            self.update("indexing")
            seeds = []
            package = folder / zip_intake.PACKAGE_FILE
            if package.is_file():
                digest = await asyncio.to_thread(file_sha256, package)
                trusted = trusted_package(digest)
                self.record["package_sha256"] = digest
                self.record["package"] = "approved" if trusted else "ignored_unapproved"
                self.update("indexing")
                if trusted:
                    seeds.append(package)
            if self.active and self.active["id"] != folder.name:
                seeds.append(self.root / self.active["id"] / "documents.sqlite")
            result = await self.run_stage(("me4_voice", "--db", str(db_path), "ingest", str(originals),
                                           "--progressive", "--tessdata", str(self.tessdata),
                                           "--bge-model", str(self.bge_model),
                                           *(arg for seed in seeds if seed.is_file() for arg in ("--seed", str(seed)))),
                                          folder, indexing=True)
            self.publish(folder, result)
            if self.record.get("caption_requested"):
                budget = self.caption_budget
                if budget:
                    self.record["visual"] = {"state": "running"}
                    self.update("indexing")
                    try:
                        self.record["visual"] = await self.run_stage((
                            "me4_voice", "--db", str(db_path), "caption", "--bge-model", str(self.bge_model),
                            "--budget-usd", str(budget)), folder, indexing=True)
                    except (OSError, ValueError):
                        self.record["visual"] = {"state": "stopped"}
                else:
                    self.record["visual"] = {"state": "disabled"}
                result = await asyncio.to_thread(coverage, db_path) or result
                self.publish(folder, result)
            if result["passages"] or result.get("visual_pages"):
                if result.get("state") == "ready" and not result.get("failures") and "sha256" in self.record:
                    self.active = self.active | {key: self.record[key] for key in
                                                 ("bytes", "sha256", "package", "package_sha256", "visual", "extraction")
                                                 if key in self.record}
                    self.active["complete"] = True
                    save(self.root / "active.json", self.active)
                self.update("complete")
            else:
                self.update("failed", "This ZIP produced no searchable text. The previous index is still available.")
        except (OSError, ValueError) as error:
            self.update("failed", str(error))

    async def status(self, request):
        if not self.record:
            return web.json_response({"upload": None})
        record = self.record.copy()
        folder = self.root / record["id"]
        snapshot = await asyncio.to_thread(coverage, folder / "documents.sqlite")
        files = await asyncio.to_thread(load, folder / "files.json")
        record["active"] = bool(self.active and self.active["id"] == record["id"])
        record["can_resume"] = record["phase"] == "failed" and files is not None and (
            snapshot is None or snapshot["state"] != "empty")
        record["coverage"] = snapshot
        if files:
            record["formats"] = dict(Counter(file["status"] for file in files))
            skipped = [file for file in files if not file["status"].startswith("ready_")]
            record["skipped"] = skipped[:30]
        if snapshot:
            snapshot["failure_count"] = len(snapshot["failures"])
            snapshot["failures"] = [{**file, "path": str(Path(file["path"]).relative_to(folder / "originals"))}
                                    for file in snapshot["failures"][:30]]
        return web.json_response({"upload": record})
