import asyncio
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from contextlib import asynccontextmanager
from types import SimpleNamespace
from zipfile import ZipFile

from aiohttp.web_protocol import RequestPayloadError
import pytest

from me4_voice.corpus_upload import CorpusUpload, save


def request(data, name="synthetic.zip", interrupted=False):
    class Body:
        async def iter_chunked(self, size):
            yield data
            if interrupted:
                raise RequestPayloadError("simulated disconnected client")
    return SimpleNamespace(content_type="application/zip", headers={"X-ME4-Filename": name},
                           content_length=len(data) + interrupted, content=Body())


def archive():
    buffer = BytesIO()
    with ZipFile(buffer, "w") as output:
        output.writestr("Manuals/rule.md", "A specific wait time.")
        output.writestr("Office/log.xls", "unsupported")
    return buffer.getvalue()


def test_upload_validates_app_paths_and_retains_current_index(tmp_path, monkeypatch):
    async def exercise():
        uploads = CorpusUpload(tmp_path/"uploads", tmp_path/"baseline.sqlite", tmp_path, tmp_path)
        paused = asyncio.Event()

        async def run_stage(args, folder, *, indexing=False):
            from me4_voice.zip_intake import extract_zip
            if not indexing:
                return extract_zip(folder/"archive.zip", folder/"originals")
            await paused.wait()
            return {"passages": 1}

        monkeypatch.setattr(uploads, "run_stage", run_stage)
        async with asynccontextmanager(uploads.lifecycle)(None):
            invalid_type = request(archive())
            invalid_type.content_type = "application/octet-stream"
            assert (await uploads.receive(invalid_type)).status == 415
            assert (await uploads.receive(request(archive(), "../escape.zip"))).status == 400
            assert (await uploads.receive(request(b"broken"))).status == 202
            await uploads.task
            assert uploads.active_db == tmp_path/"baseline.sqlite"
            assert uploads.record["phase"] == "failed"
            assert "Invalid ZIP" in uploads.record["error"]
            assert (await uploads.receive(request(b"partial", interrupted=True))).status == 400
            assert not (uploads.root/uploads.record["id"]/"archive.part").exists()
            assert (await uploads.receive(request(archive()))).status == 202
            assert (await uploads.receive(request(archive()))).status == 409
            assert uploads.active_db == tmp_path/"baseline.sqlite"
            paused.set()
            await uploads.task
            assert uploads.record["phase"] == "complete"
            assert uploads.active_db == uploads.root/uploads.record["id"]/"documents.sqlite"
            report = json.loads((uploads.root/uploads.record["id"]/"files.json").read_text())
            assert {row["status"] for row in report} == {"ready_for_ingest", "unsupported_format"}

    asyncio.run(exercise())


@pytest.mark.parametrize("has_archive", [False, True])
def test_restarts_accepted_upload_or_clears_partial_transfer(tmp_path, monkeypatch, has_archive):
    async def exercise():
        uploads = CorpusUpload(tmp_path/"uploads", tmp_path/"baseline.sqlite", tmp_path, tmp_path)
        identity = "a"*32
        uploads.root.mkdir(mode=0o700)
        folder = uploads.root/identity
        folder.mkdir()
        (folder/("archive.zip" if has_archive else "archive.part")).write_bytes(archive())
        save(uploads.root/"upload.json", {"id": identity, "name": "test.zip", "phase": "receiving", "bytes": 12})
        save(uploads.root/"active.json", {"id": "b"*32, "name": "earlier.zip"})

        async def process(resumed):
            assert resumed == folder
            uploads.update("complete")

        monkeypatch.setattr(uploads, "process", process)
        async with asynccontextmanager(uploads.lifecycle)(None):
            if has_archive:
                await uploads.task
                assert uploads.record["phase"] == "complete"
            else:
                assert uploads.record["phase"] == "failed"
                assert uploads.task is None
                assert not (folder/"archive.part").exists()
            assert uploads.active_db == uploads.root/("b"*32)/"documents.sqlite"

    asyncio.run(exercise())


def test_import_stages_run_in_their_own_bounded_scope_when_configured(tmp_path, monkeypatch):
    import shutil
    import subprocess
    from me4_voice import corpus_upload

    monkeypatch.delenv("ME4_INGEST_SCOPE", raising=False)
    assert corpus_upload.stage_prefix("abc") == ()
    monkeypatch.setenv("ME4_INGEST_SCOPE", "1")
    prefix = corpus_upload.stage_prefix("51bdbed625d549cc")
    assert prefix[1:5] == ("--user", "--scope", "--quiet", "--collect")
    assert {"--property=MemoryMax=1536M", "--property=CPUWeight=20", "--property=IOWeight=20"} <= set(prefix)
    if shutil.which("systemd-run") is None or subprocess.run(
            [*prefix, "/bin/true"], capture_output=True, timeout=20).returncode:
        pytest.skip("no user systemd manager here; the prefix itself is checked above")
    cgroup = subprocess.run([*corpus_upload.stage_prefix("51bdbed625d549cc"), "/bin/cat", "/proc/self/cgroup"],
                            capture_output=True, text=True, timeout=20).stdout
    assert "/me4-ingest-51bdbed625d5-" in cgroup, "the stage is charged to its own scope, not the dashboard"


def test_duplicate_upload_reopens_ready_index_and_only_approved_package_is_used(tmp_path, monkeypatch):
    from me4_voice import progressive, zip_intake
    from me4_voice.corpus_upload import file_sha256

    async def exercise():
        root = tmp_path / "uploads"
        baseline = tmp_path / "baseline.sqlite"
        stages = []
        model = tmp_path / "bge"
        model.mkdir()
        for name in progressive.MODEL_FILES:
            (model / name).write_bytes(b"fp16")

        async def run_stage(args, folder, *, indexing=False):
            stages.append(args)
            originals = folder / "originals"
            if not indexing:
                return zip_intake.extract_zip(folder / "archive.zip", originals)
            with progressive.writer(folder / "documents.sqlite") as db:
                active_model = Path(args[args.index("--bge-model") + 1])
                progressive.publish_native(db, originals, {
                    "root": str(originals), "model": progressive.asset_digest(active_model, progressive.MODEL_FILES),
                })
                with db:
                    db.execute("INSERT INTO progressive_vectors SELECT id, X'00' FROM evidence")
                return progressive.status(db)

        buffer = BytesIO()
        with ZipFile(buffer, "w") as output:
            output.writestr("Manuals/rule.md", "The current cutoff is 41 seconds.")
            output.writestr(zip_intake.PACKAGE_NAME, "untrusted supplied evidence")
        data = buffer.getvalue()
        monkeypatch.delenv("ME4_TRUSTED_KNOWLEDGE_SHA256", raising=False)
        uploads = CorpusUpload(root, baseline, tmp_path, model)
        monkeypatch.setattr(uploads, "run_stage", run_stage)
        async with asynccontextmanager(uploads.lifecycle)(None):
            await uploads.receive(request(data))
            await uploads.task
            prior = uploads.active_db
            assert uploads.record["package"] == "ignored_unapproved"
            assert "--seed" not in stages[-1]

        uploads = CorpusUpload(root, baseline, tmp_path, model)
        monkeypatch.setattr(uploads, "run_stage", run_stage)
        async with asynccontextmanager(uploads.lifecycle)(None):
            answer = await uploads.receive(request(data))
            assert json.loads(answer.text) == {"id": prior.parent.name, "reused": True}
            assert uploads.active_db == prior and len(stages) == 2
            monkeypatch.setenv("ME4_TRUSTED_KNOWLEDGE_SHA256", file_sha256(prior.parent / zip_intake.PACKAGE_FILE))
            answer = await uploads.receive(request(data))
            assert json.loads(answer.text)["id"] != prior.parent.name
            await uploads.task
            assert uploads.record["package"] == "approved"
            assert stages[-1].count("--seed") == 2  # approved package and trusted local active index
            assert prior.is_file()
            with sqlite3.connect(uploads.active_db) as db:
                assert db.execute("SELECT text FROM evidence").fetchone()[0] == "The current cutoff is 41 seconds."

        int8 = tmp_path / "bge-int8"
        int8.mkdir()
        for name in progressive.MODEL_FILES:
            (int8 / name).write_bytes(b"int8" if name.endswith(".onnx") else b"fp16")
        before = uploads.active_db
        uploads = CorpusUpload(root, baseline, tmp_path, int8)
        monkeypatch.setattr(uploads, "run_stage", run_stage)
        async with asynccontextmanager(uploads.lifecycle)(None):
            answer = await uploads.receive(request(data))
            assert json.loads(answer.text)["id"] != before.parent.name
            await uploads.task
            assert before.is_file()
            assert uploads.active_db.parent.name == json.loads(answer.text)["id"]
            with sqlite3.connect(uploads.active_db) as db:
                assert db.execute("SELECT value FROM progressive_config WHERE key='model'").fetchone()[0] == (
                    progressive.asset_digest(int8, progressive.MODEL_FILES)
                )

    asyncio.run(exercise())


def test_a_start_pauses_unfinished_indexing_until_the_owner_resumes_it(tmp_path, monkeypatch):
    async def exercise():
        uploads = CorpusUpload(tmp_path/"uploads", tmp_path/"baseline.sqlite", tmp_path, tmp_path)
        identity = "a"*32
        uploads.root.mkdir(mode=0o700)
        folder = uploads.root/identity
        folder.mkdir()
        (folder/"archive.zip").write_bytes(archive())
        save(folder/"files.json", [])
        save(uploads.root/"upload.json", {"id": identity, "name": "big.zip", "phase": "indexing", "bytes": 12})
        resumed = []

        async def process(folder):
            resumed.append(folder)
            uploads.update("complete")

        monkeypatch.setattr(uploads, "process", process)
        async with asynccontextmanager(uploads.lifecycle)(None):
            assert uploads.task is None and not resumed, "nothing indexes until the owner resumes"
            assert uploads.record["phase"] == "failed" and "Resume" in uploads.record["error"]
            assert (await uploads.retry(None)).status == 202
            await uploads.task
            assert resumed == [folder] and uploads.record["phase"] == "complete"

    asyncio.run(exercise())


def test_visual_upload_requires_opt_in_and_configured_budget(tmp_path, monkeypatch):
    async def exercise():
        uploads = CorpusUpload(tmp_path / "uploads", tmp_path / "none.sqlite", tmp_path, tmp_path)
        stages = []

        async def run_stage(args, folder, *, indexing=False):
            stages.append(args)
            return {"files": [], "passages": 1} if not indexing else {"state": "ready", "passages": 1}

        monkeypatch.setattr(uploads, "run_stage", run_stage)
        opted_in = request(archive())
        opted_in.headers["X-ME4-Visual-Captions"] = "1"
        monkeypatch.delenv("ME4_VISUAL_CAPTION_BUDGET_USD", raising=False)
        async with asynccontextmanager(uploads.lifecycle)(None):
            assert (await uploads.receive(opted_in)).status == 403
            assert not stages
            monkeypatch.setenv("ME4_VISUAL_CAPTION_BUDGET_USD", ".1")
            assert (await uploads.receive(request(archive()))).status == 202
            await uploads.task
            assert len(stages) == 2 and all("caption" not in stage for stage in stages)
            assert (await uploads.receive(opted_in)).status == 202
            await uploads.task
            assert stages[-1][3] == "caption"
            assert stages[-1][-2:] == ("--budget-usd", "0.1")

    asyncio.run(exercise())
