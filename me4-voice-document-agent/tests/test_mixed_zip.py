"""One unfamiliar mixed ZIP end to end: every format, exact citations, calculations, malformed files, restart and OCR.

The table planner is a provider double; OCR is the real Tesseract engine in PyMuPDF when ME4_TEST_TESSDATA is set.
"""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mixed_packet import packet, picture  # noqa: E402
from me4_voice import index, progressive, tables, zip_intake  # noqa: E402
from me4_voice.index import retrieve  # noqa: E402

TESSDATA = Path(os.environ.get("ME4_TEST_TESSDATA", "/nonexistent"))
FACTS = {  # question -> (file, exact locator)
    "Kestrel commissioning pressure bar": ("annual-review.pdf", "page 2"),
    "escalate duty engineer failed restarts": ("Präsentation.pptx", "slide 2"),
    "insulated gloves Kestrel pumps": ("handbook.docx", "Safety (paragraph 2)"),
    "valve wrench torque": ("handbook.docx", "Safety (table 1, rows 1–2)"),
    "spare impeller bay": ("notes.md", "Notes (lines 3–3)"),
    "inspector Lindqvist Ridge litres": ("ledger.csv", "rows 2–4"),
}


def plan(**values):
    body = {"abstain": False, "table": "", "operation": "sum", "column": "", "filters": [], "group_by": ""} | values
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(body)}}], "usage": {}}, 3.0


class MixedZipTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        (self.base / "packet.zip").write_bytes(packet())
        self.report = zip_intake.extract_zip(self.base / "packet.zip", self.base / "docs")
        self.root = (self.base / "docs").resolve()
        self.db = sqlite3.connect(self.base / "index.sqlite")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)

    def publish(self):
        return progressive.publish_native(self.db, self.root, {"root": str(self.root)})

    def errors(self, column):
        return {Path(path).name: error for path, error in self.db.execute(
            f"SELECT path, {column} FROM progressive_sources WHERE {column} IS NOT NULL")}

    def test_intake_reports_every_entry(self):
        statuses = {Path(f["path"]).name: f["status"] for f in self.report["files"]}
        self.assertEqual((statuses["video.mp4"], statuses[".DS_Store"]), ("unsupported_format", "skipped_hidden"))
        self.assertEqual(statuses["whiteboard.png"], "ready_for_ingest")
        self.assertEqual(sum(s == "ready_for_ingest" for s in statuses.values()), 13)

    def test_interrupted_publish_restarts_cleanly_and_bad_files_fail_alone(self):
        real, seen = progressive.extract, []

        def dies_on_the_fifth_file(path, data, found=None):
            seen.append(path.name)
            if len(seen) == 5:
                raise KeyboardInterrupt("power loss")
            return real(path, data, found)

        with patch.object(progressive, "extract", side_effect=dies_on_the_fifth_file), \
                self.assertRaises(KeyboardInterrupt):
            self.publish()
        self.assertEqual(len(seen), 5)
        # The interrupted batch rolled back whole: no file is half-published, and status reports native work pending.
        self.assertEqual(self.db.execute("SELECT count(*) FROM progressive_sources").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM evidence").fetchone()[0], 0)
        index = progressive.status(self.db)
        self.assertEqual((index["state"], index["native_pending"]), ("indexing", 13))
        self.assertEqual(self.publish(), (0, 9), "nine good files; the four malformed ones fail alone")
        self.assertEqual(self.errors("native_error"), {"bad.png": "ValueError", "corrupt.pdf": "FileDataError",
                                                       "empty.pptx": "KeyError", "truncated.xlsx": "BadZipFile"})
        self.assertEqual(self.publish(), (9, 0), "unchanged good files are reused; failed ones are retried")
        self.assertEqual(len(self.errors("native_error")), 4)
        for question, (name, locator) in FACTS.items():
            with self.subTest(question=question):
                top = retrieve(self.db, question)[0]
                self.assertEqual((Path(top["path"]).name, top["locator"]), (name, locator))

    def test_committed_batches_are_searchable_during_the_import_and_reused_after_an_interruption(self):
        real, seen, visible = progressive.extract, [], []
        reader = sqlite3.connect(self.base / "index.sqlite")

        def dies_on_the_ninth_file(path, data, found=None):
            seen.append(path.name)
            visible.append(reader.execute("SELECT count(*) FROM progressive_sources").fetchone()[0])
            if len(seen) == 9:
                raise KeyboardInterrupt("power loss")
            return real(path, data, found)

        with patch.object(progressive, "COMMIT_FILES", 3), \
                patch.object(progressive, "extract", side_effect=dies_on_the_ninth_file), \
                self.assertRaises(KeyboardInterrupt):
            self.publish()
        reader.close()
        self.assertEqual(visible[:7], [0, 0, 0, 3, 3, 3, 6], "another connection sees each batch as it commits")
        committed = self.db.execute("SELECT count(*) FROM progressive_sources").fetchone()[0]
        self.assertEqual(committed, 6)
        self.assertEqual(progressive.status(self.db)["native_pending"], 13 - 6)
        good = self.db.execute("SELECT count(*) FROM progressive_sources WHERE native_error IS NULL").fetchone()[0]
        reused, indexed = self.publish()
        self.assertEqual((reused, reused + indexed), (good, 9), "committed good files are not parsed again")
        index = progressive.status(self.db)
        self.assertEqual((index["native_pending"], index["state"]), (0, "incomplete"))
        self.assertEqual(index["passages"], self.db.execute("SELECT count(*) FROM evidence").fetchone()[0])

    def test_exact_calculations_cite_sheet_rows(self):
        self.publish()
        trials = self.db.execute("SELECT id FROM data_tables WHERE sheet='Trials'").fetchone()[0]
        ledger = self.db.execute("SELECT id FROM data_tables WHERE path LIKE '%ledger.csv'").fetchone()[0]
        with patch.object(tables.openrouter, "request_completion", side_effect=[
                plan(table=trials, operation="average", column="Yield",
                     filters=[{"column": "Site", "op": "eq", "value": "harbour"}]),
                plan(table=ledger, column="litres", filters=[{"column": "inspector", "op": "eq", "value": "okafor"}])]):
            yields = tables.answer(self.db, "Average yield at Harbour?")
            litres = tables.answer(self.db, "How many litres did Okafor inspect?")
        self.assertEqual(yields["calculation"]["results"][0]["value"], "65.75")
        self.assertEqual(yields["sources"][0]["locator"], "sheet Trials, rows 2, 4, column Yield")
        self.assertEqual(litres["calculation"]["results"][0]["value"], "2680")
        self.assertEqual(litres["sources"][0]["locator"], "rows 2, 4, column litres")

    @unittest.skipUnless((TESSDATA / "eng.traineddata").exists(), "ME4_TEST_TESSDATA not set")
    def test_photos_and_scanned_pages_are_read_with_ocr_and_resume(self):
        self.publish()
        self.assertEqual(progressive.enrich_ocr(self.db, self.root, TESSDATA), (5, 3))
        self.assertEqual(self.errors("ocr_error"), {})
        for question, name, locator in (("hydrant flush due", "whiteboard.png", "image"),
                                        ("filter cartridge order", "receipt.jpg", "image"),
                                        ("lockout key cabinet", "scanned.pdf", "page 2")):
            with self.subTest(question=question):
                top = retrieve(self.db, question)[0]
                self.assertEqual((Path(top["path"]).name, top["locator"]), (name, locator))
        self.assertIn("14 March", retrieve(self.db, "hydrant flush")[0]["text"])
        self.assertEqual(progressive.enrich_ocr(self.db, self.root, TESSDATA), (0, 0), "a restart does not redo OCR")
        photo = self.root / "Packet/photos/whiteboard.png"
        photo.write_bytes(picture("Hydrant flush moved to 21 March"))
        self.publish()
        self.assertEqual(progressive.enrich_ocr(self.db, self.root, TESSDATA), (1, 1))
        self.assertIn("21 March", retrieve(self.db, "hydrant flush")[0]["text"])


class ImageGuardTests(unittest.TestCase):
    def test_headers_are_validated_before_decoding(self):
        import pymupdf

        png = picture("x")
        decoded = pymupdf.Pixmap(png)
        self.assertEqual(index.image_size(png), (decoded.width, decoded.height))
        self.assertEqual(index.image_size(picture("x", "jpg")), (decoded.width, decoded.height))
        huge = png[:16] + (20_000).to_bytes(4, "big") + (20_000).to_bytes(4, "big") + png[24:]
        with self.assertRaisesRegex(ValueError, "50 megapixels"):
            index.image_size(huge)
        for bad in (b"", b"\xff\xd8\xff", b"GIF89a", png[:12]):
            with self.assertRaises(ValueError):
                index.image_size(bad)

    def test_large_photos_are_reduced_and_alpha_removed_before_ocr(self):
        import pymupdf

        wide = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 9000, 300), True)
        wide.clear_with(255)
        (locator, pixmap), = progressive.visual_pages(Path("wide.png"), wide.tobytes("png"))
        self.assertEqual((locator, pixmap.width, pixmap.alpha), ("image", 2250, 0))
        self.assertEqual(list(index.extract(Path("wide.png"), wide.tobytes("png"))), [], "text comes from OCR only")
