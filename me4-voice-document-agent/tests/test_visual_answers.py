from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from me4_voice import __main__ as app, progressive, visual
from me4_voice.index import evidence_id


def reply(**changes):
    selected = {"abstain": False, "source_id": "I1", "answer": "red circles", "count": 3} | changes
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(selected)}}]}


class VisualAnswerTest(unittest.TestCase):
    def setUp(self):
        try:
            import pymupdf
        except ImportError:
            self.skipTest("Visual answers require PyMuPDF")
        self.pdf = pymupdf
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = self.root / "signs.pdf"
        with self.pdf.open() as document:
            for color in ((0, 1, 0), (1, 0, 0)):
                page = document.new_page(width=80, height=80)
                page.draw_rect(page.rect, color=None, fill=color)
            self.path.write_bytes(document.tobytes())
        self.hit = self.row(self.path, "page 2", "@ au")

    def row(self, path, locator, text=""):
        digest = sha256(path.read_bytes()).hexdigest()
        return {"id": evidence_id(self.root, path, digest, locator), "path": str(path), "locator": locator,
                "digest": digest, "text": text}

    def ask_with(self, hit, *, enable=True):
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            progressive.publish_native(db, self.root, {"root": str(self.root)})
            with db:
                db.execute("UPDATE progressive_sources SET ocr_done=1")
                db.execute("CREATE TABLE progressive_visual_pages (id, path, locator, digest)")
                db.execute("INSERT INTO progressive_visual_pages VALUES (?, ?, ?, ?)",
                           tuple(hit[k] for k in ("id", "path", "locator", "digest")))
                db.execute("CREATE TABLE progressive_visual_hints (id, description)")
                db.execute("INSERT INTO progressive_visual_hints VALUES (?, ?)", (hit["id"], "derived hint only"))
            with patch.object(progressive, "retrieve_dense", return_value=[hit]):
                return app.ask(db, "What shape?", self.root, visual_answers=enable)

    def test_opt_in_uses_exact_pdf_page_and_publishes_a_pixel_citation(self):
        with (patch.object(app, "complete_visual", return_value=(reply(), 1)) as model,
              patch.object(app, "complete") as text_model):
            answer = self.ask_with(self.hit)
        text_model.assert_not_called()
        images = model.call_args.args[1]
        bound, png = images["I1"]
        self.assertEqual(bound, self.hit)
        self.assertEqual(self.pdf.Pixmap(png).pixel(10, 10), (255, 0, 0))
        self.assertEqual((answer["answer"], answer["count"]), ("3 red circles", 3))
        self.assertEqual(answer["sources"], [{"id": self.hit["id"], "path": str(self.path),
                                              "locator": "page 2", "evidence_kind": "pixels"}])

    def test_exact_pptx_slide_uses_existing_raster_picture_selection(self):
        from pptx import Presentation

        path = self.root / "signs.pptx"
        deck = Presentation()
        for locator in ("page 1", "page 2"):
            slide = deck.slides.add_slide(deck.slide_layouts[6])
            png = visual.original_pixels(self.row(self.path, locator))
            slide.shapes.add_picture(BytesIO(png), 0, 0, width=deck.slide_width, height=deck.slide_height)
        deck.save(path)
        png = visual.original_pixels(self.row(path, "slide 2"))
        self.assertEqual(self.pdf.Pixmap(png).pixel(10, 10), (255, 0, 0))
        with self.assertRaisesRegex(ValueError, "out of range"):
            visual.original_pixels(self.row(path, "slide 3"))

    def test_rejects_unbound_citations_and_invalid_counts(self):
        images = {"I1": (self.hit, visual.original_pixels(self.hit))}
        for selected, reason in ((reply(source_id="I2"), "unknown_visual_evidence_id"),
                                 (reply(count=True), "invalid_model_response"),
                                 (reply(abstain=True, answer="", source_id="", count=-1), "insufficient_evidence")):
            result = app.verify_visual(selected, images)
            self.assertEqual((result["reason"], result["sources"]), (reason, []))
        self.path.write_bytes(b"changed after the image was sent")
        self.assertEqual(app.verify_visual(reply(), images)["reason"], "source_changed_reingest")
        with self.assertRaises(visual.SourceChanged):
            visual.original_pixels(self.hit)

    def test_invalid_render_abstains_without_spending(self):
        with (patch.object(app, "complete_visual") as model, patch.object(app, "complete") as text_model):
            answer = self.ask_with(self.row(self.path, "page 8"))
        model.assert_not_called()
        text_model.assert_not_called()
        self.assertEqual((answer["reason"], answer["sources"]), ("visual_context_unavailable", []))

    def test_standard_text_mode_does_not_send_pixels(self):
        with (patch.object(app, "complete_visual") as model,
              patch.object(app, "complete", return_value=({}, 1)) as text_model):
            self.ask_with(self.hit, enable=False)
        model.assert_not_called()
        text_model.assert_called_once_with("What shape?", [self.hit])
