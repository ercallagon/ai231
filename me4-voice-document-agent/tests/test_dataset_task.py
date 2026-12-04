"""One instruction: indexed tables -> computed CSV -> durable GitHub task, with loopback and planner doubles."""
import csv
import io
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from me4_voice import analysis, github_task, jobs, openrouter, tables, voice_server
from test_analysis import DEPOTS, SHIPMENTS, plan
import test_github_task
from test_github_task import Planner

INSTRUCTION = ("Join shipments with depots, calculate cost per region and commit the CSV to a new public repository "
               "called depot-costs as costs.csv")


class DatasetTask(unittest.TestCase):
    setUp = test_github_task.GitHubTaskTests.setUp
    tearDown, run_worker = test_github_task.GitHubTaskTests.tearDown, test_github_task.GitHubTaskTests.run_worker

    def index(self):
        path = Path(self.tmp.name) / "index.sqlite"
        db = sqlite3.connect(path)
        with db:
            for name, lines in (("shipments.csv", SHIPMENTS), ("depots.csv", DEPOTS)):
                source, data = Path(self.tmp.name) / name, "\n".join(lines).encode()
                source.write_bytes(data)
                tables.store(db, source, __import__("hashlib").sha256(data).hexdigest(),
                             tables.file_tables(source, data), lambda key, n=name: n + key)
        db.close()
        return path

    def start(self, planner, origin="typed", index=True):
        reply = ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(plan())}}]}, 1.0)
        queued = voice_server.submit_task(self.db, "", {"kind": github_task.KIND, "instruction": INSTRUCTION},
                                          origin, document_db=self.index() if index else None)
        self.job_id = queued["id"]
        with patch.object(openrouter, "request_completion", return_value=reply):
            return self.run_worker(planner)

    def planner(self, content=analysis.PLACEHOLDER, path="costs.csv"):
        return Planner(("create_repository", "depot-costs", {"name": "depot-costs", "private": False, "description": ""}),
                       ("write_files", "depot-costs", {"branch": "", "message": "Add costs",
                                                       "files": [{"path": path, "content": content}]}))

    def test_one_typed_instruction_publishes_swifts_own_rows_and_verifies_them(self):
        planner = self.planner()
        job = self.start(planner)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertEqual(planner.seen[0]["dataset"]["rows"], 2)
        self.assertIn("2 computed rows", job["result"]["answer"])
        stored = self.fake.blobs[self.fake.files_at("swift-test/depot-costs")["costs.csv"]]
        stored = stored.decode() if isinstance(stored, bytes) else stored
        rows = {r["Region (depots.csv)"]: int(r["Parcels"]) for r in csv.DictReader(io.StringIO(stored))}
        self.assertEqual(rows, {"upland": 100, "coast": 50})

    def test_a_planner_written_table_is_refused_and_nothing_changes(self):
        job = self.start(self.planner(content="region,total\nupland,1\n"))
        self.assertEqual(job["status"], "failed")
        self.assertNotIn("swift-test/depot-costs", self.fake.repos)

    def test_spoken_requests_still_wait_for_approval(self):
        job = self.start(self.planner(), origin="voice")
        self.assertEqual(job["status"], "awaiting_approval", job["error"])
        self.assertNotIn("swift-test/depot-costs", self.fake.repos)

    def test_a_missing_index_changes_nothing(self):
        job = self.start(self.planner(), index=False)
        self.assertEqual(job["status"], "failed")
        self.assertNotIn("swift-test/depot-costs", self.fake.repos)
