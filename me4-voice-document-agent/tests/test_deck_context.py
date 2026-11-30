"""Focused checks for retrieval-only context and portable vector compatibility."""

import sqlite3
from contextlib import closing

from me4_voice import progressive as p
from me4_voice.__main__ import verify
from me4_voice.index import retrieve
from pptx import Presentation


def test_context_is_searchable_but_cannot_be_quoted(tmp_path):
    deck = Presentation()
    for title in ("North inlet AH-BRIEF-41", "Maintenance seats: 15"):
        deck.slides.add_slide(deck.slide_layouts[5]).shapes.title.text = title
    deck.save(tmp_path / "briefing.pptx")
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        p.publish_native(db, tmp_path, {"root": str(tmp_path)})
        hits = retrieve(db, "inlet")
        slide = next(row for row in hits if row["locator"] == "slide 2")
        assert slide["text"] == "Maintenance seats: 15"
        assert "deck_context" not in slide
        bad = {"choices": [{"finish_reason": "stop", "message": {"content":
               '{"abstain":false,"quotes":[{"id":"%s","quote":"North inlet AH-BRIEF-41"}]}' % slide["id"]}}]}
        assert verify(bad, [slide])["reason"] == "unsupported_quote"
        pairs = db.execute(f"SELECT e.locator, {p.embedding_text(db)} FROM evidence e").fetchall()
        assert dict(pairs)["slide 2"] == "North inlet AH-BRIEF-41 Maintenance seats: 15"
