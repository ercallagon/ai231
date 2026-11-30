from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from me4_voice import __main__ as cli, agent, progressive, visual_captions
from me4_voice.__main__ import retrieve_evidence


class VisualCaptionTest(TestCase):
    def setUp(self):
        try:
            import numpy
            import pymupdf
        except ImportError:
            self.skipTest("NumPy and PyMuPDF are needed for the visual pipeline")
        self.pymupdf = pymupdf
        self.vector = numpy.ones(progressive.DIMENSIONS, dtype="<f4")
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = root / "originals"
        self.root.mkdir()
        self.index = root / "documents.sqlite"
        self.source = self.root / "chart.pdf"
        self.make_chart(self.source, .3)
        self.publish(self.index, self.root)
        model = self.enterContext(patch.object(progressive, "indexed_model")).return_value
        model.passage_embed.side_effect = lambda texts, **_: iter([self.vector] * len(texts))
        model.query_embed.side_effect = lambda _: iter([self.vector])

    def make_chart(self, path, hue):
        with self.pymupdf.open() as pdf:
            page = pdf.new_page(width=480, height=300)
            for number, height in enumerate((80, 170, 100)):
                left = 60 + number * 110
                page.draw_rect((left, 240 - height, left + 75, 240), color=None, fill=(hue, .2, .7))
            with self.pymupdf.open() as label:
                title = label.new_page(width=200, height=24)
                title.insert_text((8, 16), "Quarterly sales")
                page.insert_image((55, 10, 255, 34), pixmap=title.get_pixmap())
            path.write_bytes(pdf.tobytes())

    def publish(self, path, root):
        with progressive.writer(path) as db:
            progressive.publish_native(db, root, {"root": str(root), "version": progressive.VERSION,
                                                   "model": "test", "ocr": "test"})
            with db:
                db.execute("UPDATE progressive_sources SET ocr_done=1")

    def reply(self):
        return {"id": "generation-1", "choices": [{"finish_reason": "stop", "message": {
            "content": "Three purple bars, the middle one is taller"}}], "usage": {"cost": .0005}}, 10

    def test_textless_page_is_searchable_by_original_pixels_and_changed_bytes_invalidate(self):
        with patch.object(visual_captions, "describe", return_value=self.reply()) as describe:
            result = visual_captions.enrich(self.index, self.root, .01)
            repeat = visual_captions.enrich(self.index, self.root, .01)
            self.assertEqual((result["linked"], result["billed_usd"], repeat["provider_calls"]), (1, .0005, 0))
            self.assertEqual(describe.call_count, 1)
            with closing(sqlite3.connect(self.index)) as db:
                text, status, images = retrieve_evidence(db, "Which purple bar is taller?", self.root,
                                                         visual_answers=True)
                self.assertEqual(text, [], "derived captions are not answer evidence")
                self.assertEqual((status["state"], status["visual_pages"]), ("ready", 1))
                [image] = images
                self.assertEqual((image["path"], image["locator"], image["text"]), (str(self.source), "page 1", ""))
            self.make_chart(self.source, .8)
            self.publish(self.index, self.root)
            self.assertEqual(visual_captions.enrich(self.index, self.root, .01)["linked"], 1)
            self.assertEqual(describe.call_count, 2)

    def test_uncertain_request_is_reserved_and_never_repeated_on_a_new_upload(self):
        with patch.object(visual_captions, "describe", side_effect=RuntimeError("timeout")) as describe:
            first = visual_captions.enrich(self.index, self.root, .01)
            self.assertEqual((first["state"], first["uncertain_requests"]), ("provider_unavailable", 1))
            moved = self.root.parent / "unpacked-again"
            moved.mkdir()
            shutil.copy(self.source, moved / "renamed.pdf")
            fresh = moved / "copy.sqlite"
            self.publish(fresh, moved)
            with progressive.writer(fresh) as db:
                progressive.adopt_enrichment(db, self.index)
            repeated = visual_captions.enrich(fresh, self.root, .01)
            self.assertEqual((repeated["state"], repeated["provider_calls"], repeated["uncertain_requests"]),
                             ("partial", 0, 1))
            describe.assert_called_once()

    def test_uploaded_visual_question_uses_one_local_retrieval_and_one_visual_answer(self):
        with patch.object(visual_captions, "describe", return_value=self.reply()):
            visual_captions.enrich(self.index, self.root, .01)
        response = {"abstain": False, "source_id": "I1", "answer": "middle bar", "count": -1,
                    "requested_series": "", "visible_series": "Quarterly sales"}
        model = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(response)}}]}
        with patch.dict(os.environ, {"ME4_VISUAL_ANSWERS": "1"}), \
                patch.object(agent.openrouter, "request_completion") as router, \
                patch.object(cli, "complete_visual", return_value=(model, 10)) as answer:
            result = agent.turn(self.index, "Which bar is tallest in the uploaded chart?", self.root, web=False)
        router.assert_not_called()
        answer.assert_called_once()
        self.assertEqual((result["route"], result["answer"], result["sources"][0]["locator"]),
                         ("documents", "middle bar", "page 1"))
