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

    def ask_with(self, hit, *, enable=True, question="What shape?"):
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            progressive.publish_native(db, self.root, {"root": str(self.root)})
            with db:
                db.execute("UPDATE progressive_sources SET ocr_done=1")
                db.execute("INSERT INTO progressive_vectors SELECT id, X'00' FROM evidence")
                db.execute("CREATE TABLE progressive_visual_pages (id, path, locator, digest)")
                db.execute("INSERT INTO progressive_visual_pages VALUES (?, ?, ?, ?)",
                           tuple(hit[k] for k in ("id", "path", "locator", "digest")))
                db.execute("CREATE TABLE progressive_visual_hints (id, description)")
                db.execute("INSERT INTO progressive_visual_hints VALUES (?, ?)", (hit["id"], "derived hint only"))
            with patch.object(progressive, "retrieve_dense", return_value=[hit]):
                return app.ask(db, question, self.root, visual_answers=enable)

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

    def test_chart_trend_uses_all_years_and_includes_an_interior_peak(self):
        question = "How did the depot output chart change from 2019 to 2022?"
        with patch.object(app, "complete_visual", return_value=(
                reply(answer="", count=-1, values=["13%", "21%", "33%", "24%"],
                      requested_series="depot output", visible_series="Depot output"), 1)) as model:
            result = self.ask_with(self.hit, question=question)
        self.assertEqual(model.call_args.kwargs["years"], (2019, 2020, 2021, 2022))
        self.assertEqual(result["answer"], "It went from 13% in 2019 to 24% in 2022, with a peak of 33% in 2021.")
        self.assertEqual(result["sources"][0]["locator"], "page 2")
        with patch.object(app, "complete_visual", return_value=(
                reply(answer="", count=-1, values=["13%", "24%"],
                      requested_series="depot output", visible_series="Depot output"), 1)):
            partial = self.ask_with(self.hit, question=question)
        self.assertEqual((partial["reason"], partial["sources"]), ("incomplete_chart_series", []))

    def test_a_shared_unit_on_every_value_moves_to_the_answer(self):
        question = "How did the depot output chart change from 2019 to 2022?"
        series = {"requested_series": "depot output", "visible_series": "Depot output"}
        with patch.object(app, "complete_visual", return_value=(
                reply(answer="9 MWh increase", count=-1, values=["14 MWh", "41 MWh", "28 MWh", "32 MWh"], **series), 1)):
            result = self.ask_with(self.hit, question=question)
        self.assertEqual(result["answer"], "It went from 14 MWh in 2019 to 32 MWh in 2022, with a peak of 41 MWh in 2020.")
        with patch.object(app, "complete_visual", return_value=(
                reply(answer="18 MWh increase, with the peak in 2022", count=-1, values=["14", "41", "28", "32"],
                      **series), 1)):
            result = self.ask_with(self.hit, question=question)
        self.assertEqual(result["answer"], "It went from 14 in 2019 to 32 in 2022, with a peak of 41 in 2020.")
        for values in (["14 MWh", "41 GWh", "28 MWh", "32 MWh"], ["14 MWh", "41", "28 MWh", "32 MWh"],
                       ["14 MWh", "41 MWh", "28 MWh"]):
            with patch.object(app, "complete_visual", return_value=(
                    reply(answer="", count=-1, values=values, **series), 1)):
                self.assertEqual(self.ask_with(self.hit, question=question)["reason"], "incomplete_chart_series")

    def test_a_visible_series_named_verbatim_in_the_question_matches(self):
        question = ("In the Lumenford depot energy performance chart, how much did recovered braking energy change "
                    "from 2020 to 2025?")
        self.assertTrue(app.chart_subject_matches(question, "Lumenford depot energy performance",
                                                  "Recovered braking energy"))
        self.assertFalse(app.chart_subject_matches(question, "Lumenford depot energy performance",
                                                   "Recovered heating energy"))
        self.assertFalse(app.chart_subject_matches("How many expedited reports were received in 2011?",
                                                   "total reports", "Expedited"))  # one word is not enough

    def test_explicit_annual_range_does_not_need_trend_wording(self):
        self.assertEqual(app.chart_years("What was the graph's forecast for each year from 2022 to 2024?"),
                         (2022, 2023, 2024))
        self.assertEqual(app.chart_years("Who ran the plant each year from 2022 to 2024?"), ())

    def test_chart_title_and_short_legend_are_verified_separately(self):
        question = "What was the Bracken measured heat trend from 2022 to 2025 in the chart? Give each year."
        years = (2022, 2023, 2024, 2025)
        labels = {"requested_subject": "Bracken measured heat", "visible_subject": "Bracken seasonal heat",
                  "multiple_series": True, "requested_series": "measured", "visible_series": "Measured"}
        images = {"I1": (self.hit, visual.original_pixels(self.hit))}
        model = dict(answer="MWh", count=-1, values=["31", "65", "47", "56"]) | labels
        result = app.verify_visual(reply(**model), images, years=years, question=question)
        self.assertEqual(result["answer"], "31 MWh in 2022, 65 MWh in 2023, 47 MWh in 2024, and 56 MWh in 2025.")
        self.assertEqual(result["sources"][0]["locator"], self.hit["locator"])
        for changes in ({"visible_subject": "Westmoor seasonal heat"}, {"visible_series": "Forecast"},
                        {"requested_series": "forecast", "visible_series": "Forecast"},
                        {"requested_series": "", "visible_series": ""}):
            with self.subTest(changes=changes):
                result = app.verify_visual(reply(**(model | changes)), images, years=years, question=question)
                self.assertEqual((result["reason"], result["sources"]), ("chart_subject_unverified", []))

    def test_a_single_truncated_word_can_be_confirmed_by_the_visible_label(self):
        question = "According to Asterhaven's district, he recovery chart, what was the trend?"
        requested = "Asterhaven's district heat recovery"
        self.assertTrue(app.chart_subject_matches(question, requested, "District heat recovery"))
        self.assertFalse(app.chart_subject_matches(question, requested, "Winter peak load"))
        self.assertFalse(app.chart_subject_matches(question.replace("he recovery", "load recovery"),
                                                  requested, "District heat recovery"))

    def test_chart_fallback_checks_four_rows_but_sends_only_two_originals(self):
        raster = self.root / "charts.pdf"
        pixels = visual.original_pixels(self.hit)
        with self.pdf.open() as document:
            for _ in range(2):
                page = document.new_page(width=80, height=80)
                page.insert_image(page.rect, stream=pixels)
            raster.write_bytes(document.tobytes())
        wrong = self.row(raster, "page 1", "Winter peak load")
        target = self.row(raster, "page 2", "District heat recovery")
        text = self.row(self.path, "section 1", "Unrelated")
        selected = dict(answer="46 MWh", count=-1, requested_series="district, he recovery")
        question = "What did the district, he recovery chart end at?"
        with (patch.object(app, "retrieve_evidence", return_value=([wrong, text, target, wrong], None, [])),
              patch.object(visual, "figure_rows", wraps=visual.figure_rows) as figures,
              patch.object(app, "complete_visual", side_effect=[
                  (reply(**selected, visible_series="Winter peak load"), 1),
                  (reply(**selected, source_id="I2", visible_series="District heat recovery"), 1),
              ]) as model):
            bad = app.ask(None, question, visual_answers=True)
            good = app.ask(None, question, visual_answers=True)
        self.assertEqual((bad["reason"], bad["sources"]), ("chart_subject_unverified", []))
        self.assertEqual((good["answer"], good["sources"][0]["locator"]), ("46 MWh", "page 2"))
        self.assertEqual(len(figures.call_args.args[0]), 4)
        self.assertEqual(len(model.call_args.args[1]), 2)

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

    def test_title_only_pptx_raster_uses_opted_in_visual_path(self):
        from pptx import Presentation

        path = self.root / "titled.pptx"
        deck = Presentation()
        png = visual.original_pixels(self.hit)
        for with_picture, with_body in ((True, False), (True, True), (False, False)):
            slide = deck.slides.add_slide(deck.slide_layouts[5])
            slide.shapes.title.text = "Regional hold schedule"
            if with_picture:
                slide.shapes.add_picture(BytesIO(png), 0, 0, width=deck.slide_width, height=deck.slide_height)
            if with_body:
                table = slide.shapes.add_table(1, 1, 0, 0, deck.slide_width, deck.slide_height).table
                table.cell(0, 0).text = "North allocation is eight days"
        deck.save(path)

        title_and_raster = self.row(path, "slide 1", "Regional hold schedule OCR output")
        with (patch.object(app, "complete_visual", return_value=(reply(answer="9 days", count=-1), 1)) as model,
              patch.object(app, "complete") as text_model):
            answer = self.ask_with(title_and_raster)
        text_model.assert_not_called()
        self.assertEqual(model.call_args.args[1]["I1"], (title_and_raster, png))
        self.assertEqual(answer["answer"], "9 days")
        self.assertEqual(answer["sources"], [{"id": title_and_raster["id"], "path": str(path),
                                              "locator": "slide 1", "evidence_kind": "pixels"}])

        for hit, enable in ((title_and_raster, False), (self.row(path, "slide 2", "Native table body"), True),
                            (self.row(path, "slide 3", "Regional hold schedule"), True)):
            with (self.subTest(hit=hit, enable=enable), patch.object(app, "complete_visual") as model,
                  patch.object(app, "complete", return_value=({}, 1)) as text_model):
                self.ask_with(hit, enable=enable)
                model.assert_not_called()
                text_model.assert_called_once_with("What shape?", [hit])

        self.assertFalse(visual.title_raster_slide(title_and_raster | {"digest": "stale"}))

    def test_a_found_figure_page_answers_a_visual_question_without_a_caption(self):
        # Live round 4: the chart page was retrieved by its text, but only captioned pages could send pixels.
        raster = self.root / "chart.pdf"
        with self.pdf.open() as document:  # a slide exported as a picture, with its labels as a text layer
            page = document.new_page(width=80, height=80)
            page.insert_image(page.rect, stream=visual.original_pixels(self.hit))
            page.insert_text((4, 20), "2014 2015 36 32", fontsize=6)
            raster.write_bytes(document.tobytes())
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            progressive.publish_native(db, self.root, {"root": str(self.root)})
            figure, text_only = self.row(raster, "page 1", "2014 2015 36 32"), self.row(self.path, "page 9", "x")
            for hits, question, pixels in (([figure], "What does the chart show for 2018?", True),
                                           ([figure], "Who can authorize the inspection?", False),
                                           ([text_only, figure], "What does the chart show for 2018?", True),
                                           ([text_only], "What does the chart show?", False)):
                with (self.subTest(question=question, hits=len(hits)),
                      patch.object(progressive, "retrieve_dense", return_value=hits),
                      patch.object(app, "complete_visual", return_value=(reply(answer="36", count=-1, requested_series="",
                                                               visible_series="Annual output"), 1)) as model,
                      patch.object(app, "complete", return_value=({}, 1)) as text_model):
                    with db:
                        db.execute("UPDATE progressive_sources SET ocr_done=1")
                        db.execute("INSERT OR IGNORE INTO progressive_vectors SELECT id, X'00' FROM evidence")
                    answer = app.ask(db, question, self.root, visual_answers=True)
                    self.assertEqual(model.called, pixels)
                    if not pixels and app.CHART_SUBJECT.search(question):
                        text_model.assert_not_called()
                        self.assertEqual(answer["reason"], "visual_context_unavailable")
                    else:
                        self.assertEqual(text_model.called, not pixels)
                    if pixels:
                        self.assertEqual(model.call_args.args[1]["I1"][0], figure)
                        self.assertEqual(answer["sources"][0]["evidence_kind"], "pixels")
            with (patch.object(progressive, "retrieve_dense", return_value=[figure]),
                  patch.object(app, "complete_visual") as model, patch.object(app, "complete", return_value=({}, 1))):
                app.ask(db, "What does the chart show for 2018?", self.root, visual_answers=False)
            model.assert_not_called()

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

    def test_unrelated_visual_candidate_does_not_take_over_text_question(self):
        question = "Who can authorize the inspection?"
        with (patch.object(app, "complete_visual") as model,
              patch.object(app, "complete", return_value=({}, 1)) as text_model):
            self.ask_with(self.hit, question=question)
        model.assert_not_called()
        text_model.assert_called_once_with(question, [self.hit])


def test_named_page_reaches_the_agent_without_ocr_or_retrieval(tmp_path, monkeypatch):
    import pymupdf
    from me4_voice import agent

    root = tmp_path / "originals"
    root.mkdir()
    path = root / "Field_atlas.pdf"
    with pymupdf.open() as pdf:
        for color in ((0, 1, 0), (1, 0, 0)):
            page = pdf.new_page(width=80, height=80)
            page.draw_rect(page.rect, color=None, fill=color)
        pdf.save(path)
    db_path = tmp_path / "index.sqlite"

    def register():
        with closing(sqlite3.connect(db_path)) as db:
            db.row_factory = sqlite3.Row
            progressive.publish_native(db, root, {"root": str(root)})
            assert db.execute("SELECT count(*) FROM evidence").fetchone()[0] == 0

    register()
    monkeypatch.setenv("ME4_VISUAL_ANSWERS", "1")
    question = "What color is on page 2 of Field atlas?"
    with (patch.object(app, "retrieve_evidence", side_effect=AssertionError("unexpected retrieval")),
          patch.object(app, "complete_visual", return_value=(reply(answer="red", count=-1), 1)) as model):
        result = agent.turn(db_path, question, web=False)
        (row, pixels), = model.call_args.args[1].values()
        assert row["text"] == ""
        assert pymupdf.Pixmap(pixels).pixel(10, 10) == (255, 0, 0)
        assert (result["route"], result["answer"], result["sources"][0]["locator"]) == ("documents", "red", "page 2")
        assert result["sources"][0]["id"] == evidence_id(root, path, sha256(path.read_bytes()).hexdigest(), "page 2")
        for bad in ("page 9", "page 0", "page 1 to 2"):
            refused = agent.turn(db_path, question.replace("page 2", bad), web=False)
            assert refused["reason"] == "visual_context_unavailable"
        missing = agent.turn(db_path, question.replace("Field atlas", "missing-atlas.pdf"), web=False)
        assert missing["reason"] == "visual_context_unavailable"
        other = root / "other"
        other.mkdir()
        (other / path.name).write_bytes(path.read_bytes())
        register()
        assert agent.turn(db_path, question, web=False)["reason"] == "visual_context_unavailable"
        scoped = agent.turn(db_path, question.replace("Field atlas", "other/Field_atlas.pdf"), web=False)
        assert scoped["sources"][0]["path"] == str(other / path.name)
        (other / path.name).unlink()
        register()
        with path.open("ab") as changed:
            changed.write(b"invalidated")
        with closing(sqlite3.connect(db_path)) as db:
            refused = app.ask(db, "What color is on page 2 of originals/Field_atlas.pdf?", visual_answers=True)
        assert refused["reason"] == "source_changed_reingest" and not refused["sources"]
        assert model.call_count == 2


def test_lexical_caption_candidate_is_only_a_route_to_original_pixels(tmp_path):
    import pymupdf

    root = tmp_path / "originals"
    root.mkdir()
    path = root / "plates.pdf"
    with pymupdf.open() as pdf:
        for color in ((0, 1, 0), (1, 0, 0)):
            page = pdf.new_page(width=80, height=80)
            page.draw_rect(page.rect, color=None, fill=color)
        pdf.save(path)
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        progressive.publish_native(db, root, {"root": str(root)})
        digest = sha256(path.read_bytes()).hexdigest()
        identity = evidence_id(root, path, digest, "page 2")
        with db:
            progressive.store_visual_hints(db, [(identity, str(path), "page 2", digest)],
                                           [(identity, "northern survey plate with a red shape", b"unused")],
                                           overwrite=True)
        question = "In the engraving on the northern survey plate, is the central mark red?"
        with patch.object(app, "complete_visual", return_value=(reply(answer="red rectangle", count=-1), 1)) as model:
            answer = app.ask(db, question, visual_answers=True)
            (row, image), = model.call_args.args[1].values()
            assert row["text"] == "" and "description" not in row
            assert pymupdf.Pixmap(image).pixel(10, 10) == (255, 0, 0)
            assert answer["sources"][0]["locator"] == "page 2"
            model.reset_mock()
            with db:
                progressive.forget_source(db, str(path))
            assert db.execute("SELECT count(*) FROM progressive_visual_fts").fetchone()[0] == 0
            assert app.ask(db, question, visual_answers=True)["status"] == "abstained"
            model.assert_not_called()


def test_blind_cover_match_expands_two_original_plates(tmp_path, monkeypatch):
    import pymupdf
    from me4_voice import agent

    root = tmp_path / "originals"
    root.mkdir()
    path = root / "unfamiliar.pdf"
    with pymupdf.open() as pdf, pymupdf.open() as pixels:
        pdf.new_page().insert_text((36, 35), "Northern survey plate follows this page. Southern survey plate next.")
        for fill in ((1, 0, 0), (0, 1, 0)):
            raster = pixels.new_page(width=100, height=100)
            raster.draw_rect(raster.rect, color=None, fill=fill)
            page = pdf.new_page(width=100, height=100)
            page.insert_image(page.rect, pixmap=raster.get_pixmap())
        pdf.save(path)
    db_path = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db_path)) as db:
        db.row_factory = sqlite3.Row
        progressive.publish_native(db, root, {"root": str(root)})
        assert db.execute("SELECT count(*) FROM evidence").fetchone()[0] == 1
        hits = app.retrieve_evidence(db, "Which color is on the northern survey plate?")[0]
        assert visual.cover_pages(db, "Which chart shows a recovered heat peak?", hits) == []

    monkeypatch.setenv("ME4_VISUAL_ANSWERS", "1")
    with patch.object(app, "complete_visual", return_value=(reply(answer="red", count=-1), 1)) as model:
        result = agent.turn(db_path, "Which color is on the northern survey plate?", web=False)
        images = model.call_args.args[1]
        assert [row["locator"] for row, _ in images.values()] == ["page 2", "page 3"]
        assert "Northern survey plate" in images["I1"][0]["navigation"]
        assert pymupdf.Pixmap(images["I1"][1]).pixel(10, 10) == (255, 0, 0)
        assert (result["status"], result["sources"][0]["locator"]) == ("answered", "page 2")

        digest = sha256(path.read_bytes()).hexdigest()
        identity = evidence_id(root, path, digest, "page 1")
        with closing(sqlite3.connect(db_path)) as db, db:
            progressive.store_visual_hints(db, [(identity, str(path), "page 1", digest)],
                                           [(identity, "northern survey plate", b"unused")], overwrite=True)
        result = agent.turn(db_path, "Which color is on the northern survey plate?", web=False)
        assert result["sources"][0]["locator"] == "page 2"
        assert [row["locator"] for row, _ in model.call_args.args[1].values()] == ["page 2", "page 3"]


def test_facing_page_keeps_original_locator_and_rejects_unsafe_anchors(tmp_path):
    import shutil
    import pymupdf

    root = tmp_path / "originals"
    root.mkdir()
    path = root / "sample.pdf"
    question = "What appears in the Akpatok Island satellite plate?"
    with pymupdf.open() as pdf, pymupdf.open() as raster:
        picture = raster.new_page(width=100, height=100)
        picture.draw_rect(picture.rect, color=None, fill=(1, 0, 0))
        for n in range(1, 6):
            page = pdf.new_page(width=160, height=100)
            if n == 1:
                page.insert_text((15, 30), "Contents: Akpatok Island, Canada")
            if n == 3:
                page.insert_text((15, 30), "Akpatok Island")
            if n in {2, 4}:
                page.insert_image(page.rect, pixmap=picture.get_pixmap())
        pdf.save(path)
    with closing(sqlite3.connect(tmp_path / "index.sqlite")) as db:
        db.row_factory = sqlite3.Row
        progressive.publish_native(db, root, {"root": str(root)})

        def inspect(_, images):
            assert [row["locator"] for row, _ in images.values()] == ["page 2", "page 4"]
            assert images["I1"][0]["navigation_locator"] == "page 3"
            image = pymupdf.Pixmap(images["I2"][1])
            assert image.pixel(image.width // 2, image.height // 2) == (255, 0, 0)
            return reply(answer="red", count=-1, source_id="I2"), 1

        with patch.object(app, "complete_visual", side_effect=inspect) as model:
            result = app.ask(db, question, visual_answers=True)
        assert result["status"] == "answered", result
        assert result["sources"][0]["locator"] == "page 4"
        model.assert_called_once()
        hits = app.retrieve_evidence(db, question)[0]
        assert visual.facing_pages(db, "Image of an unlisted site?", hits) == []
        # An OCR/index-only match on page 5 cannot create a second native caption.
        with db:
            digest = hits[0]["digest"]
            locator = "page 5"
            progressive.add_passage(db, progressive.evidence_id(root, path, digest, locator),
                                    str(path), locator, digest, "Akpatok Island")
        assert len(visual.facing_pages(db, question, hits)) == 2
        duplicate = root / "duplicate.pdf"
        shutil.copyfile(path, duplicate)
        progressive.publish_native(db, root, {"root": str(root)})
        assert visual.facing_pages(db, question, hits) == []
        duplicate.unlink()
        progressive.publish_native(db, root, {"root": str(root)})
        with path.open("ab") as changed:
            changed.write(b"\nchanged")
        with patch.object(app, "complete_visual") as model:
            assert app.ask(db, question, visual_answers=True)["reason"] == "source_changed_reingest"
        model.assert_not_called()
