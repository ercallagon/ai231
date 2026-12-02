from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

try:
    from me4_voice.voice_server import index_keyterms, keyterm_aliases, spoken, spoken_locator
except ImportError:  # aiohttp is only in requirements-voice.txt
    index_keyterms = None
from me4_voice.index import ingest


@unittest.skipIf(index_keyterms is None, "voice requirements not installed")
class VoiceTextTest(unittest.TestCase):
    def test_spoken_answer_names_original_location(self):
        result = {"status": "answered", "answer": "The Juniper pump waits 45 seconds.",
                  "sources": [{"path": "/docs/03-runbook.md", "locator": "Commissioning / Restart (lines 9–9)"}]}
        self.assertEqual(spoken(result), "The Juniper pump waits 45 seconds. That is from runbook, "
                                         "Commissioning, Restart, line 9.")
        self.assertEqual(spoken_locator("lines 3–5"), "lines 3 to 5")
        self.assertEqual(spoken_locator("rows 137–139, 370–371, 373–377, …, column INJURIES_DIRECT"),
                         "several matching rows, column INJURIES_DIRECT")
        self.assertEqual(spoken_locator("rows 2–3, 6–7, column units"), "rows 2–3, 6–7, column units")
        from me4_voice.voice_server import spoken_name
        self.assertEqual([spoken_name(p) for p in ("/d/01_operations_review.pdf", "Marrowfen_board_minutes.md",
                                                   "NASA_Earth_2019.pdf", "2023.csv", "x/.env")],
                         ["operations review", "Marrowfen board minutes", "NASA Earth 2019", "2023", ".env"])
        self.assertEqual(spoken_locator("slide 2"), "slide 2")

    def test_abstention_is_spoken_without_citation(self):
        result = {"status": "abstained", "answer": "I could not verify an answer from the indexed evidence.", "sources": []}
        self.assertEqual(spoken(result), result["answer"])

    def test_keyterms_come_from_indexed_headings_and_names(self):
        with TemporaryDirectory() as directory:
            Path(directory, "runbook.md").write_text("# Commissioning\n## Restart Kestrel-64\nThe Juniper pump waits 45 seconds.\n")
            db_path = Path(directory) / "index.sqlite"
            with closing(sqlite3.connect(db_path)) as db:
                ingest(db, Path(directory))
            terms = index_keyterms(db_path)
        self.assertTrue({"Commissioning", "Restart", "Juniper"} <= set(terms))
        self.assertNotIn("The", terms)
        self.assertEqual(terms[0], "Kestrel-64")
        alias = keyterm_aliases(terms)["Kestrel-64"]
        for phrase in ("Kestrel sixty four", "kestrel-sixty-four", "Kestrel 64"):
            self.assertEqual(alias.sub("Kestrel-64", f"{phrase} waits 64 seconds"), "Kestrel-64 waits 64 seconds")
        self.assertIsNone(alias.search("Kestrel sixty five or Kestrel-640"))


if __name__ == "__main__":
    unittest.main()


class SpokenCitationTests(unittest.TestCase):
    def test_web_answer_speaks_without_pronunciation_markup_or_repeated_sources(self):
        # Pi 2026-11-29, batch 1 C02: the spoken text read out IPA and "en.wikipedia.org and en.wikipedia.org".
        quote = ("Canberra (/ˈkænbrə/ⓘKAN-brə; Ngunawal: Kanbarra) is the capital city of Australia\n"
                 "With an estimated population of 484,630 as of 2025")
        result = {"status": "answered", "answer": quote, "sources": [
            {"url": "https://en.wikipedia.org/wiki/Canberra", "quote": quote},
            {"url": "https://en.wikipedia.org/wiki/Canberra#Population", "quote": quote}]}
        self.assertEqual(spoken(result), "Canberra is the capital city of Australia. With an estimated population "
                                         "of 484,630 as of 2025. That is from wikipedia.org.")
        self.assertIn("/ˈkænbrə/", result["sources"][0]["quote"], "the cited quote itself is unchanged")
        brief = {"status": "answered", "answer": "The capital of Australia is Canberra",
                 "sources": [{"url": "https://www.britannica.com/place/Canberra"}]}
        self.assertEqual(spoken(brief), "The capital of Australia is Canberra. That is from britannica.com.")
        plain = {"status": "answered", "answer": "Water boils at 100 °C at sea level (212 °F).[3]", "sources": [
            {"url": "https://bbc.co.uk/x"}]}
        self.assertEqual(spoken(plain), "Water boils at 100 °C at sea level (212 °F). That is from bbc.co.uk.")

