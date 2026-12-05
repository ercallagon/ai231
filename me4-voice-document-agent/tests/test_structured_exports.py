import asyncio
from base64 import b64decode
import json
import sqlite3
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from me4_voice import analysis, github_task, jobs, openrouter, voice_server
from test_analysis import database, plan
from test_github_task import GitHubTaskTests as GitHubFixture, Planner


QUESTION = "Calculate the sum of units by team in rehearsal-synthetic and export as JSON and PDF."
TOKEN = "s" * 40
ROWS = [["East", "8"], ["West", "6"]]


def fixture_index(path):
    source = database({"rehearsal-synthetic.csv": ["Team,Units", "East,3", "West,6", "East,5"]})
    source.commit()
    with sqlite3.connect(path) as db:
        source.backup(db)
    source.close()
    chosen = plan(table="rehearsal-synthetic.csvtable:", join={"table": "", "column": "", "other_column": "",
                   "type": "inner"}, derived=[], group_by=["Team"],
                   measures=[{"op": "sum", "column": "Units", "name": "Total units"}],
                   sort=[{"column": "Team", "direction": "asc"}])
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(chosen)}}]}, 0


def test_structured_exports_use_authenticated_turn_and_fail_closed(tmp_path):
    index = str(tmp_path / "documents.sqlite")
    response = fixture_index(index)

    async def exercise():
        async with TestClient(TestServer(voice_server.build_app(index, token=TOKEN))) as client:
            unsigned = await client.post("/api/turn", json={"question": QUESTION})
            assert unsigned.status == 401
            headers = {"Authorization": f"Bearer {TOKEN}"}
            with patch.object(openrouter, "request_completion", return_value=response):
                signed = await client.post("/api/turn", json={"question": QUESTION}, headers=headers)
                answer = await signed.json()
                assert answer["status"] == "answered", answer
                exports = answer["analysis_exports"]
                parsed = json.loads(exports["json"])
                assert parsed["columns"] == ["Team", "Total units"]
                assert parsed["rows"] == ROWS
                assert parsed["sources"] == [{"file": "rehearsal-synthetic.csv", "locator": "table"}]
                (tmp_path / "result.pdf").write_bytes(b64decode(exports["pdf"], validate=True))
                with patch.object(analysis, "tabular_pdf", side_effect=RuntimeError("render failed")):
                    failed = await client.post("/api/turn", json={"question": QUESTION},
                                               headers=headers)
                    failure = await failed.json()
                    assert failure["reason"] == "export_failed", failure
                    assert not failure.get("analysis_exports")

    asyncio.run(exercise())


def test_spoken_publication_reads_back_both_formats_on_named_branch(tmp_path):
    index = str(tmp_path / "documents.sqlite")
    response = fixture_index(index)
    case = GitHubFixture()
    case.setUp()
    try:
        name = "swift-test/site"
        repo = case.fake.add_repo(name)
        repo["refs"]["rehearsal"] = repo["refs"]["main"]
        original_head = repo["refs"]["main"]
        paths = {"json": "out/results.json", "pdf": "out/results.pdf"}
        planner = Planner(("write_files", name, {"branch": "rehearsal", "files": [
            {"path": path, "content": github_task.DATASET_SLOTS[kind]} for kind, path in paths.items()]}))
        request = ("Calculate sum of units by team from rehearsal-synthetic and publish as JSON and PDF "
                   "to GitHub repository swift-test/site on branch rehearsal.")
        case.job_id = jobs.submit_task(case.db, github_task.KIND, {"instruction": request, "origin": "voice",
                                       "context_repositories": []}, document_db=index)
        with patch.object(openrouter, "request_completion", return_value=response):
            job = case.run_worker(planner)
            assert job["status"] == "awaiting_approval", job.get("error")
            assert not case.fake.writes()
            jobs.decide(case.db, case.job_id, job["approval"]["id"], True)
            job = case.run_worker(planner)
        assert job["status"] == "completed", job.get("error")
        receipt = job["result"]["receipts"][0]
        assert receipt["branch"] == "rehearsal"
        assert receipt["commit"] == repo["refs"]["rehearsal"]
        assert repo["refs"]["main"] == original_head
        files = case.fake.files_at(name, "rehearsal")
        assert json.loads(case.fake.blobs[files[paths["json"]]])["rows"] == ROWS
        (tmp_path / "committed.pdf").write_bytes(case.fake.blobs[files[paths["pdf"]]])
    finally:
        case.tearDown()
