"""Questions spanning several indexed documents: real FTS retrieval, a quote-selector double, per-file provenance."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from me4_voice import __main__ as qa
from me4_voice.index import ingest


def reply(content):
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}], "usage": {}}, 10.0


class MultiDocumentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name).resolve() / "docs"
        folder.mkdir()
        (folder / "manual-2024.md").write_text("# Pump\n\nThe pump test pressure is 6 bar.\n")
        (folder / "bulletin-2026.md").write_text("# Pump update\n\nThe pump test pressure is now 7 bar.\n")
        (folder / "lunch.md").write_text("# Lunch\n\nSandwiches arrive at noon.\n")
        self.db = Path(tmp.name) / "documents.sqlite"
        with closing(sqlite3.connect(self.db)) as db:
            ingest(db, folder)

    def ask(self, question, model):
        with closing(sqlite3.connect(self.db)) as db, patch.object(qa, "complete", side_effect=model):
            db.row_factory = sqlite3.Row
            return qa.ask(db, question)

    def test_conflicting_documents_both_reach_the_selector_and_an_answer_cites_each_file(self):
        seen = {}

        def selector(question, evidence):
            seen["files"] = sorted(Path(row["path"]).name for row in evidence)
            ids = {Path(row["path"]).name: row["id"] for row in evidence}
            return reply({"abstain": False, "quotes": [
                {"id": ids["manual-2024.md"], "quote": "The pump test pressure is 6 bar."},
                {"id": ids["bulletin-2026.md"], "quote": "The pump test pressure is now 7 bar."}]})

        result = self.ask("What is the pump test pressure?", selector)
        self.assertEqual(seen["files"], ["bulletin-2026.md", "manual-2024.md"], "both versions, not the lunch note")
        self.assertEqual(result["status"], "answered")
        self.assertEqual(sorted(Path(s["path"]).name for s in result["sources"]), ["bulletin-2026.md", "manual-2024.md"])
        self.assertTrue(all(s["locator"] and s["quote"] for s in result["sources"]))

    def test_an_abstention_on_conflict_has_no_partial_citations(self):
        result = self.ask("What is the pump test pressure?", lambda q, e: reply({"abstain": True, "quotes": []}))
        self.assertEqual((result["status"], result["sources"]), ("abstained", []))
        self.assertEqual(result["reason"], "insufficient_evidence")


if __name__ == "__main__":
    unittest.main()
