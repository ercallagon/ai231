import sqlite3
from unittest.mock import patch

import pytest
import xlsxwriter

from me4_voice import agent, index, openrouter


@pytest.mark.parametrize(("formula", "cached", "reserve", "expected"), [
    ("=D2+E2", 25, 7, None),
    ("=$D$2*$E$2", 126, 7, None),
    ("=D2+E2", 26, 7, "do not reproduce"),
    ("=D2+E3", 33, 7, "different row"),
    ("=D2+E2", 18, None, "no verifiable numerical value"),
    ("=SUM(D2:E2)", 25, 7, "needs a different proof"),
])
def test_formula_provenance_checks_exact_source_cells(tmp_path, formula, cached, reserve, expected):
    original = tmp_path / "Test Inventory.xlsx"
    with xlsxwriter.Workbook(original) as book:
        first = book.add_worksheet("Other")
        first.write_row(0, 0, ["SKU", "Name", "Cost", "On shelf", "In reserve", "Stock Total"])
        first.write_row(1, 0, ["OTHER-1", "Other product", 11, 99, 13])
        first.write_formula(1, 5, "=D2+E2", None, 112)
        sheet = book.add_worksheet("Inventory")
        sheet.write_row(0, 0, ["SKU", "Name", "Cost", "On shelf", "In reserve", "Stock Total"])
        sheet.write_row(1, 0, ["TST-1", "First product", 11, 18, reserve])
        sheet.write_formula(1, 5, formula, None, cached)
        sheet.write_row(2, 0, ["TST-2", "Second product", 12, 1, 15])
    db = tmp_path / "index.sqlite"
    with sqlite3.connect(db) as conn:
        index.ingest(conn, tmp_path)
    q = "Give Stock Total for SKU TST-1 in Test Inventory and show its original formula and component cells."
    with patch.object(openrouter, "request_completion", side_effect=AssertionError("model should not answer")):
        result = agent.turn(db, q, web=False)
    if expected:
        assert result["status"] == "abstained"
        assert result["reason"] == "formula_provenance_unavailable"
        assert expected in result["answer"]
    else:
        assert result["status"] == "answered"
        assert f"Stock Total: {cached}" in result["answer"]
        assert "D2 (On shelf) = 18" in result["answer"] and "E2 (In reserve) = 7" in result["answer"]
        assert result["sources"][0]["locator"] == "sheet Inventory, cells F2, D2, E2"
        assert result["sources"][0]["quote"] == formula


def test_formula_proof_for_an_unknown_row_refuses_without_a_model(tmp_path):
    with xlsxwriter.Workbook(tmp_path / "Test Inventory.xlsx") as book:
        sheet = book.add_worksheet("Inventory")
        sheet.write_row(0, 0, ["SKU", "On shelf", "In reserve", "Stock Total"])
        sheet.write_row(1, 0, ["TST-1", 18, 7])
        sheet.write_formula(1, 3, "=B2+C2", None, 25)
    db = tmp_path / "index.sqlite"
    with sqlite3.connect(db) as conn:
        index.ingest(conn, tmp_path)
    q = "Give Stock Total for SKU TST-9 in Test Inventory and show its component cells."
    with patch.object(openrouter, "request_completion", side_effect=AssertionError("model should not answer")):
        result = agent.turn(db, q, web=False)
    assert result["status"] == "abstained" and result["reason"] == "formula_provenance_unavailable"
