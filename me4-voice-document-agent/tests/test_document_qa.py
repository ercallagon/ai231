from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from me4_voice.__main__ import verify
from me4_voice.index import ingest, retrieve


class DocumentQATest(unittest.TestCase):
    def setup_index(self, directory, db):
        source = Path(directory) / "manual.md"
        source.write_text("# Operations\n## Restart\nThe Juniper pump waits 45 seconds.\n")
        ingest(db, Path(directory))
        rows = retrieve(db, "What is the Juniper pump wait?")
        self.assertEqual(len(rows), 1)
        return source, rows

    def test_reindex_keeps_citation_id_and_locates_original(self):
        with TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            source, rows = self.setup_index(directory, db)
            ingest(db, Path(directory))
            indexed = retrieve(db, "Juniper")
            self.assertEqual(rows, indexed)
            result = verify(response(indexed[0]["id"], "waits 45 seconds."), indexed)
            self.assertEqual(result["answer"], "waits 45 seconds.")
            self.assertEqual(result["sources"][0]["path"], str(source))
            self.assertEqual(result["sources"][0]["locator"], "Operations / Restart (lines 3–3)")

    def test_unknown_edited_and_stale_sources_are_rejected(self):
        with TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            source, rows = self.setup_index(directory, db)
            known_id = rows[0]["id"]
            checks = [
                (response("E-missing", "waits 45 seconds."), "unknown_evidence_id"),
                (response(known_id, "waits 54 seconds."), "unsupported_quote"),
                (response(known_id, "5 seconds."), "unsupported_quote"),
            ]
            for completion, reason in checks:
                with self.subTest(reason=reason):
                    result = verify(completion, rows)
                    self.assertEqual(result["reason"], reason)
                    self.assertEqual(result["sources"], [])
            source.write_text("The Juniper pump waits 54 seconds.\n")
            result = verify(response(known_id, "waits 45 seconds."), rows)
            self.assertEqual(result["reason"], "source_changed_reingest")
            self.assertEqual(result["sources"], [])


def response(evidence_id, quote):
    return {"choices": [{"finish_reason": "stop", "message": {
        "content": json.dumps({"abstain": False, "quotes": [{"id": evidence_id, "quote": quote}]}),
    }}]}
