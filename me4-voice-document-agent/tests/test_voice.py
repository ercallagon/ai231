from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

try:
    from me4_voice.voice_server import index_keyterms, spoken, spoken_locator
except ImportError:  # aiohttp is only in requirements-voice.txt
    index_keyterms = None
from me4_voice.index import ingest


@unittest.skipIf(index_keyterms is None, "voice requirements not installed")
class VoiceTextTest(unittest.TestCase):
    def test_spoken_answer_names_original_location(self):
        result = {"status": "answered", "answer": "The Juniper pump waits 45 seconds.",
                  "sources": [{"path": "/docs/03-runbook.md", "locator": "Commissioning / Restart (lines 9–9)"}]}
        self.assertEqual(spoken(result), "The Juniper pump waits 45 seconds. That is from 03-runbook.md, "
                                         "Commissioning, Restart, line 9.")
        self.assertEqual(spoken_locator("lines 3–5"), "lines 3 to 5")
        self.assertEqual(spoken_locator("slide 2"), "slide 2")

    def test_abstention_is_spoken_without_citation(self):
        result = {"status": "abstained", "answer": "I could not verify an answer from the indexed evidence.", "sources": []}
        self.assertEqual(spoken(result), result["answer"])

    def test_keyterms_come_from_indexed_headings_and_names(self):
        with TemporaryDirectory() as directory:
            Path(directory, "runbook.md").write_text("# Commissioning\n## Restart\nThe Juniper pump waits 45 seconds.\n")
            db_path = Path(directory) / "index.sqlite"
            with closing(sqlite3.connect(db_path)) as db:
                ingest(db, Path(directory))
            terms = index_keyterms(db_path)
        self.assertTrue({"Commissioning", "Restart", "Juniper"} <= set(terms))
        self.assertNotIn("The", terms)


if __name__ == "__main__":
    unittest.main()
