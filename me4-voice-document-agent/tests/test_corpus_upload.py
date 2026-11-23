import asyncio
from io import BytesIO
import json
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
        output.writestr("Office/log.xlsx", "unsupported")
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
