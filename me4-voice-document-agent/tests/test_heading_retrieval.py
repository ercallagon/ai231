"""Section headings as retrieval cues (FTS5 indexes passage text only; headings are unindexed locators).

Real ingestion, real SQLite FTS5 and the real hybrid ranking; no model or provider is involved.
"""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
import unittest.mock

from me4_voice import index
from me4_voice.index import ingest, retrieve

MANUAL = ("# Pump manual\n\n## Commissioning\n\nThe pump test pressure is 6 bar for 15 minutes.\n\n## Safety\n\n"
          "Isolate the supply before opening the casing.\n\n## Storage\n\nKeep the unit dry and drained.\n")


class HeadingRetrievalTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tmp / "docs").mkdir()
        (tmp / "docs" / "pump-manual.md").write_text(MANUAL)
        (tmp / "docs" / "notes.md").write_text("# Notes\n\n## Safety culture\n\nReport near misses weekly.\n")
        self.db = tmp / "documents.sqlite"
        with closing(sqlite3.connect(self.db)) as db:
            ingest(db, tmp / "docs")

    def ask(self, question):
        with closing(sqlite3.connect(f"file:{self.db}?mode=ro", uri=True)) as db:
            return [row["text"] for row in retrieve(db, question)]

    def test_a_section_named_in_the_question_is_found_when_its_text_lacks_those_words(self):
        # Live 2026-11-24: "pump manual safety" returned only the commissioning passage.
        for question in ("pump manual safety", "What are the commissioning and safety steps in the pump manual?"):
            with self.subTest(question=question):
                found = self.ask(question)
                self.assertIn("Isolate the supply before opening the casing.", found)
                self.assertIn("The pump test pressure is 6 bar for 15 minutes.", found)

    def test_text_matches_still_lead_and_unrelated_questions_gain_nothing(self):
        self.assertEqual(self.ask("test pressure")[0], "The pump test pressure is 6 bar for 15 minutes.")
        self.assertEqual(self.ask("weekly near misses")[0], "Report near misses weekly.")
        self.assertEqual(self.ask("zebra migration"), [])

    def test_words_in_most_headings_are_not_cues(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            with unittest.mock.patch.object(index, "HEADING_SELECTIVE", 1):
                self.assertEqual(index.heading_matches(db, ["pump", "manual"]), [], "3 headings say Pump manual")
                [safety] = index.heading_matches(db, ["storage"])
            self.assertEqual(safety["text"], "Keep the unit dry and drained.")
            self.assertEqual(index.heading_matches(db, ["lines"]), [], "a position suffix is not a title word")


if __name__ == "__main__":
    unittest.main()
