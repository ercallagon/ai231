"""Native vector diagrams are found from their connectors, and only relationship questions about them use pixels."""

from contextlib import closing
from hashlib import sha256
import json
import sqlite3

import pytest

from me4_voice import __main__ as app, progressive, visual

pymupdf = pytest.importorskip("pymupdf")
PROSE = "The station review records staffing and maintenance for new operators and relief crews. " * 12


def box(page, x, y, label):
    rect = pymupdf.Rect(x, y, x + 100, y + 34)
    page.draw_rect(rect)
    page.insert_textbox(rect + (2, 9, -2, 0), label, fontsize=10, align=1)


def diagram(page):
    page.insert_textbox((50, 60, 545, 300), PROSE, fontsize=11)
    for x, label in ((60, "Intake"), (220, "Filter"), (380, "Outfall")):
        box(page, x, 420, label)
    page.draw_line((160, 437), (220, 437))
    page.draw_line((320, 437), (380, 437))


def unconnected(page):
    for y, label in ((100, "Intake"), (200, "Filter"), (300, "Outfall")):
        box(page, 60, y, label)
    page.draw_line((40, 80), (560, 80))
    page.draw_line((40, 500), (560, 500))


def ruled_table(page):
    for row in range(4):
        for column in range(3):
            box(page, 60 + column * 100, 100 + row * 34, f"cell {row} {column}")
    page.draw_line((60, 134), (360, 134))


@pytest.mark.parametrize("draw, expected", [(diagram, 3), (unconnected, 0), (ruled_table, 0)])
def test_only_joined_separate_boxes_make_a_diagram(draw, expected):
    with pymupdf.open() as document:
        page = document.new_page()
        draw(page)
        assert len(visual.diagram_labels(page)) == expected
        if expected:
            assert len(page.get_text().split()) > 100 and not page.get_image_info() and visual.has_figure(page)


@pytest.mark.parametrize("question, pixels", [
    ("What feeds Outfall directly?", True),
    ("In the flowchart, does Intake lead to Outfall?", True),
    ("What does the station review record about Intake?", False),
    ("What feeds the reservoir?", False),
])
def test_relationship_questions_send_only_the_named_diagram_page(tmp_path, monkeypatch, question, pixels):
    path = tmp_path.resolve() / "station.pdf"
    with pymupdf.open() as document:
        document.new_page().insert_text((50, 60), "Cover note about the station.")
        diagram(document.new_page())
        path.write_bytes(document.tobytes())
    sent = []

    def see(question, images, **options):
        sent.append(([row["locator"] for row, _ in images.values()], options))
        selected = {"abstain": False, "source_id": "I1", "answer": "Filter", "count": -1}
        if "flowchart" in question:
            selected["answer"] = "Yes: Intake, Filter, Outfall"
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(selected)}}]}, 1.0

    monkeypatch.setattr(app, "complete_visual", see)
    monkeypatch.setattr(app, "complete", lambda *a, **k: ({"choices": []}, 1.0))
    monkeypatch.setattr(app, "written", lambda *a, **k: app.abstain("insufficient_evidence"))
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        progressive.publish_native(db, path.parent, {"root": str(path.parent)})
        rows = [dict(row) for row in db.execute("SELECT * FROM evidence ORDER BY locator")]
        monkeypatch.setattr(app, "retrieve_evidence", lambda *a, **k: (rows, None, []))
        result = app.ask(db, question, visual_answers=True)

    if pixels:
        assert sent == [(["page 2"], {"relations": True})]
        assert [(s["locator"], s["evidence_kind"]) for s in result["sources"]] == [("page 2", "pixels")]
    else:
        assert not sent


def test_native_prerequisite_query_follows_curves_and_explicit_empty_incoming_edges(tmp_path):
    path = tmp_path / "workshop-flowchart.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((50, 45), "Arrow A -> B: A must be completed before B.")
        box(page, 60, 100, "WB 101")
        box(page, 235, 100, "WB 105")
        box(page, 235, 155, "WB 106")
        stroke = page.new_shape()
        stroke.draw_bezier((161, 116), (190, 116), (200, 171), (234, 171))
        stroke.finish(color=(0, 0, 0), closePath=False)
        stroke.commit()
        head = page.new_shape()
        head.draw_polyline([(234, 171), (227, 168), (227, 174), (234, 171)])
        head.finish(color=None, fill=(0, 0, 0))
        head.commit()
        document.save(path)
    row = {"id": "test", "path": str(path), "digest": sha256(path.read_bytes()).hexdigest(), "locator": "page 1"}
    absent = visual.dependency_answer("What prerequisites does WB 105 have in the flowchart?", [row])
    positive = visual.dependency_answer("Which is the direct prerequisite of WB 106?", [row])
    assert "no incoming" in absent["answer"]
    assert "WB 101" in positive["answer"] and "WB 105" not in positive["answer"]
    assert positive["sources"][0]["locator"] == "page 1"
    assert visual.dependency_answer("What is the full prerequisite chain for WB 106?", [row]) is None
