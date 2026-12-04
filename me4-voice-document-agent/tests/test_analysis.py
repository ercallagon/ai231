"""Cross-table analysis and complete CSV export on independent synthetic data."""
import csv
from datetime import date
from hashlib import sha256
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from me4_voice import analysis, openrouter, tables

SHIPMENTS = ["Parcel,Depot Code,Weight,Rate,Due"] + [
    f"P{i:03d},{'NSEW'[i % 4]},{i},{(i % 5) + 1},2026-12-{(i % 28) + 1:02d}" for i in range(1, 201)]
DEPOTS = ["Depot Code,Region", "N,upland", "S,coast", "E,upland"]  # W is deliberately missing


def database(files):
    db = sqlite3.connect(":memory:")
    folder = tempfile.mkdtemp(prefix="analysis-test-")
    for name, lines in files.items():
        path, data = Path(folder) / name, "\n".join(lines).encode()
        path.write_bytes(data)
        tables.store(db, path, sha256(data).hexdigest(), tables.file_tables(path, data), lambda key, n=name: n + key)
    return db


def plan(**changes):
    base = {"abstain": False, "table": "shipments.csvtable:", "join": {"table": "depots.csvtable:",
            "column": "Depot Code", "other_column": "Depot Code", "type": "inner"},
            "derived": [{"name": "Cost", "left": "Weight", "op": "multiply", "right": "Rate"}], "filters": [],
            "group_by": ["joined.Region"], "measures": [{"op": "sum", "column": "Cost", "name": "Total"},
            {"op": "count", "column": "", "name": "Parcels"}, {"op": "max", "column": "Weight", "name": "Heaviest"}],
            "columns": [], "sort": [{"column": "Total", "direction": "desc"}], "limit": 0}
    return base | changes


class Analysis(unittest.TestCase):
    def setUp(self):
        self.db = database({"shipments.csv": SHIPMENTS, "depots.csv": DEPOTS})
        self.catalog = tables.catalog(self.db)

    def test_an_explicit_fill_changes_only_blanks_before_derivation(self):
        db = database({"shipments.csv": ["Parcel,Units", "A,4", "B,", "C,0"]})
        catalog = tables.catalog(db)
        proposed = plan(join={"table": "", "column": "", "other_column": "", "type": "inner"},
                        fill_missing=[{"column": "Units", "value": "2"}], filters=[], measures=[],
                        derived=[{"name": "Double", "left": "Units", "op": "multiply", "right": "2"}],
                        group_by=[], columns=["Parcel", "Units", "Double"], sort=[])
        analysis.check_fills(proposed, "Replace blank Units with 2 and export a CSV.")
        result = analysis.run(db, catalog, proposed)
        self.assertEqual(result["rows"], [["A", "4", "8"], ["B", "2", "4"], ["C", "0", "0"]])
        self.assertEqual(analysis.load(db, catalog[0])[1][1]["Units"], None)
        with self.assertRaises(analysis.Refused):
            analysis.check_fills(proposed, "Export the original CSV.")

    def test_cross_table_measures_match_an_independent_calculation(self):
        expected = {}
        for i in range(1, 201):
            region = {"N": "upland", "S": "coast", "E": "upland"}.get("NSEW"[i % 4])
            if region:
                total, count, heaviest = expected.get(region, (0, 0, 0))
                expected[region] = (total + i * ((i % 5) + 1), count + 1, max(heaviest, i))
        result = analysis.run(self.db, self.catalog, plan())
        self.assertEqual({r[0]: tuple(map(int, r[1:])) for r in result["rows"]}, expected)
        self.assertEqual([r[0] for r in result["rows"]], sorted(expected, key=lambda k: -expected[k][0]))
        self.assertIn("150 of 200 rows matched, 50 unmatched (dropped)", result["notes"][0])
        found = analysis.join_candidates(self.db, self.catalog)[0]
        self.assertEqual((found["column"], found["other_column"], found["shared_values"]), ("Depot Code", "Depot Code", 3))

    def test_ambiguous_joins_and_unknown_columns_are_refused(self):
        db = database({"shipments.csv": SHIPMENTS, "depots.csv": DEPOTS + ["N,coast"]})
        with self.assertRaisesRegex(analysis.Refused, "many-to-many"):
            analysis.run(db, tables.catalog(db), plan())
        with self.assertRaisesRegex(analysis.Refused, "Unknown column"):
            analysis.run(self.db, self.catalog, plan(group_by=["Region; DROP TABLE data_rows"]))

    def test_natural_two_source_request_requires_both_and_keeps_complete_intersection(self):
        db = database({
            "3-8 Market Inventory.csv": ["Item,Cost", "Rare,4", "Rare,5", "Tea,3", "Apple,4"],
            "Cedar Shop.csv": ["Item,Cost", "rare,7", "RARE,9", "Tea,1", "Orange,4"],
        })
        question = "Which items are sold by both Three Eight and Cedar Shop?"
        catalog = tables.catalog(db)
        self.assertEqual(len(analysis.cross_sources(catalog, question)), 2)
        by_file = {Path(t["path"]).name: t["id"] for t in catalog}
        base, other = by_file["3-8 Market Inventory.csv"], by_file["Cedar Shop.csv"]
        match = plan(table=base, join={"table": other, "column": "Item", "other_column": "Item",
                     "type": "intersection"}, columns=["Item"], group_by=[], measures=[], derived=[], sort=[])
        unilateral = match | {"join": {"table": "", "column": "", "other_column": "", "type": "inner"}}

        def response(value):
            return ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}],
                     "usage": {"cost": 0.001}}, 1.0)

        with patch.object(openrouter, "request_completion",
                          side_effect=[response(unilateral), response(match)]) as planner:
            answer = tables.answer(db, question)
        self.assertIn("both named workbooks", planner.call_args.args[1])
        self.assertEqual(answer["status"], "answered")
        self.assertEqual(answer["analysis_csv"], "Item\nRare\nTea\n")
        self.assertEqual(len(answer["sources"]), 2)
        self.assertNotIn("Rare", answer["spoken_answer"])
        self.assertEqual(answer["usage"]["cost"], 0.002)
        with patch.object(openrouter, "request_completion", return_value=response(unilateral)):
            refusal = tables.answer(db, question)
        self.assertEqual(refusal["reason"], "analysis_refused")
        self.assertEqual(refusal["usage"]["cost"], 0.002)

    def test_truthful_empty_intersection(self):
        db = database({"cedar.csv": ["Item,Cost", "A,1", "B,2"], "birch.csv": ["Item,Cost", "C,3", "D,4"]})
        catalog = tables.catalog(db)
        candidate = analysis.join_candidates(db, catalog, cross_file=True, intersection=True)[0]
        self.assertEqual(candidate["shared_values"], 0)
        chosen = plan(table="cedar.csvtable:", join={"table": "birch.csvtable:", "column": "Item",
                      "other_column": "Item", "type": "intersection"},
                      columns=["Item"], group_by=[], measures=[], derived=[], sort=[])
        self.assertEqual(analysis.run(db, catalog, chosen)["rows"], [])

    def test_complete_export_keeps_every_row_and_value(self):
        wanted = plan(join={"table": "", "column": "", "other_column": "", "type": "inner"}, group_by=[], measures=[],
                      derived=[{"name": "Cost", "left": "Weight", "op": "multiply", "right": "Rate"},
                               {"name": "Days", "left": "Due", "op": "days_until", "right": "2026-12-04"}],
                      columns=["Parcel", "Cost", "Days"], sort=[{"column": "Cost", "direction": "asc"}])
        result = analysis.run(self.db, self.catalog, wanted, today=date(2026, 12, 4))
        rows = list(csv.DictReader(io.StringIO(analysis.to_csv(result))))
        self.assertEqual(len(rows), 200)
        self.assertEqual({r["Parcel"]: (int(r["Cost"]), int(r["Days"])) for r in rows},
                         {f"P{i:03d}": (i * ((i % 5) + 1), (i % 28) + 1 - 4) for i in range(1, 201)})
        self.assertEqual([int(r["Cost"]) for r in rows], sorted(int(r["Cost"]) for r in rows))
        self.assertEqual(analysis.to_csv({"columns": ["a"], "rows": [["=1+1"], ["-5"]]}), "a\n'=1+1\n-5\n")

    def test_excel_export_preserves_literal_text_and_numeric_result_types(self):
        from xml.etree import ElementTree
        from zipfile import ZipFile

        payload = analysis.to_workbook({"columns": ["Name", "Difference"], "numeric_columns": [1],
                                        "rows": [["=A1+1", "3.25"], ["0042", "1234567891234567"]]})
        ns = {"sheet": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        with ZipFile(io.BytesIO(payload)) as export:
            sheet = ElementTree.fromstring(export.read("xl/worksheets/sheet1.xml"))
            strings = ElementTree.fromstring(export.read("xl/sharedStrings.xml"))
        self.assertEqual(sheet.find(".//sheet:c[@r='B2']/sheet:v", ns).text, "3.25")
        self.assertEqual(sheet.find(".//sheet:c[@r='B3']", ns).get("t"), "s")
        self.assertIsNone(sheet.find(".//sheet:f", ns))
        self.assertIn("=A1+1", "".join(strings.itertext()))
        self.assertIn("0042", "".join(strings.itertext()))

    def test_planned_answer_and_ordinary_questions_keep_the_single_table_path(self):
        reply = ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(plan(limit=1))}}]}, 1.0)
        with patch.object(openrouter, "request_completion", return_value=reply):
            found = tables.answer(self.db, "Join shipments with depots and give the top 1 region by cost")
        self.assertEqual(found["status"], "answered")
        self.assertIn("upland", found["answer"])
        one = database({"shipments.csv": SHIPMENTS})
        with patch.object(analysis, "answer", side_effect=AssertionError("ordinary question rerouted")), \
             patch.object(openrouter, "request_completion", side_effect=AssertionError("provider called")):
            found = tables.answer(one, "sum Weight")
        self.assertEqual((found["status"], found["calculation"]["results"][0]["value"]), ("answered", "20100"))


if __name__ == "__main__":
    unittest.main()


def test_literal_fill_preserves_quoted_data_and_remaining_cells():
    proposed = plan(fill_missing=[{"column": "Notes", "value": "Not recorded"}])
    analysis.check_fills(proposed, "Fill empty Notes with the literal Not recorded and preserve all existing Notes.")
    analysis.check_fills(proposed, 'Fill blank Notes with "Not recorded" and keep the original CSV order.')
    bad_case = plan(fill_missing=[{"column": "Notes", "value": "not recorded"}])
    with unittest.TestCase().assertRaises(analysis.Refused):
        analysis.check_fills(bad_case, "Fill empty Notes with the literal Not recorded and preserve all existing Notes.")


def test_named_expenses_are_required_for_net_profit():
    catalog = [{"id": "ledger", "columns": [
        {"name": c, "type": "number"} for c in ("Sales", "Unit Cost", "Storage Fees", "Wages", "Insurance")]}]
    derived = [
        {"name": "Gross", "op": "subtract", "left": "Sales", "right": "Unit Cost"},
        {"name": "Expenses", "op": "add", "left": "Storage Fees", "right": "Wages"},
        {"name": "All Expenses", "op": "add", "left": "Expenses", "right": "Insurance"},
        {"name": "Net Profit", "op": "subtract", "left": "Gross", "right": "All Expenses"},
    ]
    query = "Calculate net profit after storage fees, wages, and insurance."
    good = plan(table="ledger", join={"table": ""}, derived=derived, measures=[], columns=["Net Profit"])
    analysis.check_net_expenses(good, catalog, query)
    bad = good | {"derived": derived[:1], "columns": ["Gross"]}
    with unittest.TestCase().assertRaisesRegex(analysis.Refused, "requested expense"):
        analysis.check_net_expenses(bad, catalog, query)
    analysis.check_net_expenses(bad, catalog, "Calculate gross profit from sales minus unit cost.")
    with unittest.TestCase().assertRaises(analysis.Refused):
        analysis.check_net_expenses(good, catalog, "Calculate net profit after storage fees and delivery fees.")


def test_each_store_gap_requires_both_measures_and_their_difference():
    db = database({
        "North Depot.csv": ["Product Name,Unit Price,Unit Cost", "North Depot Tea,8,2", "Cedar Tea,7,2"],
        "South Depot.csv": ["Product Name,Unit Price,Unit Cost", "North Depot Tea,6,3", "Cedar Tea,7,2"],
        "Unrelated.csv": ["Station,Quantity", "North,2"],
    })
    query = "Using unit price minus unit cost, calculate profit per unit for North Depot Tea at each store and the gap between them."
    catalog = tables.catalog(db)
    required = analysis.cross_sources(catalog, query)
    assert {Path(path).name for path in required} == {"North Depot.csv", "South Depot.csv"}
    assert analysis.cross_sources(catalog, "What is the stock at North Depot?") == set()
    offered = [t for t in catalog if t["path"] in required]
    ids = {Path(t["path"]).stem: t["id"] for t in offered}
    match = plan(table=ids["North Depot"], join={"table": ids["South Depot"],
        "column": "Product Name", "other_column": "Product Name", "type": "inner"}, group_by=[], measures=[], sort=[],
        filters=[{"column":"Product Name","op":"eq","value":"North Depot Tea"}],
        columns=["North Profit", "South Profit", "Profit Gap"], derived=[
            {"name": "North Profit", "left": "Unit Price", "op": "subtract", "right": "Unit Cost"},
            {"name": "South Profit", "left": "joined.Unit Price", "op": "subtract", "right": "joined.Unit Cost"},
            {"name": "Profit Gap", "left": "North Profit", "op": "absolute_difference", "right": "South Profit"}])
    candidates = analysis.join_candidates(db, offered, cross_file=True)
    analysis.validate_scope(match, offered, required, candidates, query)
    assert analysis.run(db, offered, match)["rows"] == [["6", "3", "3"]]
    with unittest.TestCase().assertRaisesRegex(analysis.Refused, "both stores"):
        analysis.validate_scope(match | {"columns": ["Profit Gap"]}, offered, required, candidates, query)
