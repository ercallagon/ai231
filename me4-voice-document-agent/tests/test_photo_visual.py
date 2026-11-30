"""Photos and scans: OCR text versus visual reading of the original pixels (model doubles; no provider calls)."""

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import pymupdf

from me4_voice import __main__ as qa, agent, openrouter, visual
from me4_voice.index import EVIDENCE_SCHEMA


def chart_png():
    """A small bar chart: the tallest bar is red. The original image includes its title."""
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 200), 0)
    pixmap.set_rect(pixmap.irect, (255, 255, 255))
    for x, height, colour in ((20, 60, (0, 0, 255)), (120, 160, (255, 0, 0)), (220, 90, (0, 128, 0))):
        pixmap.set_rect(pymupdf.IRect(x, 200 - height, x + 60, 200), colour)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=300, height=200)
        page.insert_image(page.rect, pixmap=pixmap)
        page.insert_text((12, 18), "Quarterly sales")
        return page.get_pixmap().tobytes("png")


def reply(content):
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}],
            "usage": {"cost": 0.0001}, "model": "double"}, 25.0


class PhotoVisualTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.photo = root / "sales-chart.png"
        self.photo.write_bytes(chart_png())
        note = root / "notes.md"
        note.write_text("# Notes\n\nThe sales review is on Friday.\n")
        self.db = root / "documents.sqlite"
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute(EVIDENCE_SCHEMA)
            for path, locator, text in ((self.photo, "image", "Quarterly sales chart Q1 Q2 Q3"),  # as OCR stores it
                                        (note, "Notes (lines 3–3)", "The sales review is on Friday.")):
                db.execute("INSERT INTO evidence VALUES (?,?,?,?,?)",
                           (f"E-{path.stem}", str(path), locator, sha256(path.read_bytes()).hexdigest(), text))

    def ask(self, question, **kwargs):
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            return qa.ask(db, question, **kwargs)

    def test_visual_question_without_visual_answers_says_only_ocr_text_is_available(self):
        with patch.object(qa, "complete", return_value=reply({"abstain": True, "quotes": []})) as text_model, \
                patch.object(qa, "complete_visual", side_effect=AssertionError("pixels sent")):
            result = self.ask("Which bar is tallest in the sales chart?")
        text_model.assert_called_once()
        self.assertEqual((result["status"], result["reason"]), ("abstained", "visual_answers_disabled"))
        self.assertEqual(result["answer"], "I can only read the text in sales-chart.png (OCR). Answering about what "
                                           "the image shows needs visual answers, which are off on this Swift.")

    def test_text_answers_from_a_photo_are_labelled_ocr(self):
        quote = {"abstain": False, "quotes": [{"id": "E-sales-chart", "quote": "Quarterly sales chart Q1 Q2 Q3"}]}
        with patch.object(qa, "complete", return_value=reply(quote)):
            result = self.ask("Which quarters does the sales chart cover?")
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["sources"][0]["evidence_kind"], "ocr")

    def test_enabled_visual_answers_read_the_original_pixels_and_cite_them_as_a_visual_reading(self):
        seen = {}

        def vision(question, images, *, years, chart):
            self.assertTrue(chart)
            self.assertEqual(years, ())
            seen["images"] = images
            return reply({"abstain": False, "source_id": "I1", "answer": "the red middle bar", "count": -1,
                          "requested_series": "sales", "visible_series": "Quarterly sales"})

        with patch.object(qa, "complete", side_effect=AssertionError("OCR text used")), \
                patch.object(qa, "complete_visual", side_effect=vision):
            result = self.ask("Which bar is tallest in the sales chart?", visual_answers=True)
        self.assertEqual((result["status"], result["answer"]), ("answered", "the red middle bar"))
        self.assertEqual(result["sources"][0] | {}, {"id": "E-sales-chart", "path": str(self.photo),
                                                     "locator": "image", "evidence_kind": "pixels"})
        [(row, pixels)] = seen["images"].values()
        decoded = pymupdf.Pixmap(pixels)
        self.assertEqual((decoded.width, decoded.height), (300, 200), "the original pixels, not a rendering of OCR")
        self.assertEqual(decoded.pixel(150, 150), (255, 0, 0))

    def test_the_vision_model_abstaining_or_naming_unknown_evidence_never_becomes_an_answer(self):
        for content, reason in (({"abstain": True, "source_id": "", "answer": "", "count": -1}, "insufficient_evidence"),
                                ({"abstain": False, "source_id": "I9", "answer": "a cat", "count": -1},
                                 "unknown_visual_evidence_id")):
            selection = content | {"requested_series": "", "visible_series": ""}
            with self.subTest(reason=reason), patch.object(qa, "complete_visual", return_value=reply(selection)):
                result = self.ask("What colour is the tallest bar in the chart?", visual_answers=True)
                self.assertEqual((result["status"], result["reason"], result["sources"]), ("abstained", reason, []))

    def test_a_changed_photo_is_never_interpreted(self):
        self.photo.write_bytes(chart_png()[:-10] + b"0123456789")
        with patch.object(qa, "complete_visual", side_effect=AssertionError("stale pixels sent")):
            result = self.ask("Which bar is tallest in the sales chart?", visual_answers=True)
        self.assertEqual(result["reason"], "source_changed_reingest")

    def test_non_visual_questions_and_large_photos(self):
        quote = {"abstain": False, "quotes": [{"id": "E-notes", "quote": "The sales review is on Friday."}]}
        with patch.object(qa, "complete", return_value=reply(quote)), \
                patch.object(qa, "complete_visual", side_effect=AssertionError("pixels sent")):
            result = self.ask("When is the sales review?", visual_answers=True)
        self.assertEqual(result["sources"][0]["id"], "E-notes")
        big = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 5000, 2500), 1)  # alpha, above the long side
        big.clear_with(200)
        small = pymupdf.Pixmap(visual.photo_pixels(big.tobytes("png")))
        self.assertEqual((small.width, small.height, small.alpha), (1250, 625, 0))
        noisy = pymupdf.Pixmap(pymupdf.csRGB, 2048, 2048, os.urandom(2048 * 2048 * 3), 0)  # incompressible detail
        encoded = visual.photo_pixels(noisy.tobytes("png"))
        self.assertLessEqual(len(encoded), visual.MAX_IMAGE_BYTES // 2, "shrunk to fit the budget, not dropped")
        self.assertGreaterEqual(pymupdf.Pixmap(encoded).width, 512)
        jpeg = noisy.tobytes("jpeg", jpg_quality=90)
        with patch.object(openrouter, "request_completion", side_effect=lambda prompt, content, *a, **k: content):
            content = openrouter.complete_visual("q", {"I1": ({"path": "/x/p.png", "locator": "image"}, jpeg)})
        self.assertTrue(content[2]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_agent_enables_pixels_only_by_explicit_setting(self):
        with patch.dict(os.environ, {"ME4_VISUAL_ANSWERS": ""}):
            self.assertFalse(agent.visual_answers_enabled())
        with patch.dict(os.environ, {"ME4_VISUAL_ANSWERS": "1"}):
            self.assertTrue(agent.visual_answers_enabled())
            with patch.object(qa, "complete_visual",
                              return_value=reply({"abstain": False, "source_id": "I1", "answer": "red", "count": -1,
                                                  "requested_series": "", "visible_series": "Quarterly sales"})):
                result = agent.ask_sync(str(self.db), "What colour is the tallest bar in the chart?", None)
        self.assertEqual(result["sources"][0]["evidence_kind"], "pixels")


try:
    from me4_voice.voice_server import spoken
except ImportError:
    spoken = None


@unittest.skipIf(spoken is None, "voice requirements not installed")
class SpokenProvenanceTests(unittest.TestCase):
    def test_speech_says_whether_it_read_text_or_looked_at_the_image(self):
        pixels = {"status": "answered", "answer": "The red middle bar.",
                  "sources": [{"path": "/x/sales-chart.png", "locator": "image", "evidence_kind": "pixels"}]}
        ocr = {"status": "answered", "answer": "Q1 to Q3.",
               "sources": [{"path": "/x/sales-chart.png", "locator": "image", "evidence_kind": "ocr", "quote": "Q1"}]}
        self.assertEqual(spoken(pixels), "The red middle bar. That is from my reading of the image sales-chart.png "
                                         "itself, not its text.")
        self.assertEqual(spoken(ocr), "Q1 to Q3. That is from sales-chart.png, text read from the image.")


if __name__ == "__main__":
    unittest.main()
