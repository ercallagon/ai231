import sqlite3
from unittest.mock import patch

import pymupdf
import pytest

from me4_voice import agent, index


@pytest.mark.parametrize("readable", [True, False])
@pytest.mark.parametrize("listed", [True, False])
def test_diagram_and_curriculum_are_both_required(tmp_path, readable, listed):
    code = "GE 310" if listed else "GE 999"
    (tmp_path / "Program Curriculum.md").write_text(
        f"# Curriculum\n\nCourse | Immediate prerequisite\n{code} Field Geology | GE 120 Mapping\n")
    drawing = tmp_path / "Program Flowchart.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 90), "YEAR 3 SECOND SEMESTER  GE 310 Field Geology")
        pdf.save(drawing)
    db = tmp_path / "index.sqlite"
    with sqlite3.connect(db) as conn:
        index.ingest(conn, tmp_path)

    def read(db_path, question, bge_model, pages):
        assert [page["path"] for page in pages] == [str(drawing)]
        assert "GE 310" in question and "Program Flowchart.pdf" in question
        if not readable:
            return {"status": "abstained", "answer": "no", "sources": []}
        return {"status": "answered", "answer": "GE 310 is in Year 3, second semester.",
                "sources": [{"path": str(drawing), "locator": "page 1", "evidence_kind": "pixels"}]}

    q = ("Use both the course flowchart and curriculum: in what semester is GE 310 scheduled, and what prerequisite "
         "does the curriculum assign to it?")
    with patch.object(agent, "visual_document_answer", side_effect=read):
        result = agent.turn(db, q, web=False)
    if readable and listed:
        assert result["status"] == "answered"
        assert "second semester" in result["answer"] and "GE 120" in result["answer"]
        assert len({s["path"] for s in result["sources"]}) == 2
    else:
        assert result["status"] == "abstained" and result["reason"] == "incomplete_mixed_evidence"
