"""Spreadsheet formulas, provenance, unavailable values, native charts, long Word tables and system files (synthetic)."""
from io import BytesIO
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from importlib.util import find_spec
import unittest
import hashlib
import json
import sqlite3
import tempfile
from unittest.mock import patch
from zipfile import ZipFile

from me4_voice import agent, agent_loop, ooxml, tables, zip_intake

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def workbook(sheets, calc=""):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {NS} {R}><sheets>' + "".join(
            f'<sheet name="{n}" sheetId="{i}" r:id="r{i}"/>' for i, n in enumerate(sheets, 1)) + f"</sheets>{calc}</workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", "<Relationships>" + "".join(
            f'<Relationship Id="r{i}" Target="worksheets/s{i}.xml"/>' for i in range(1, len(sheets) + 1)) + "</Relationships>")
        for i, cells in enumerate(sheets.values(), 1):
            rows = {}
            for ref, xml in cells.items():
                rows.setdefault(int("".join(c for c in ref if c.isdigit())), []).append(f'<c r="{ref}"{xml}</c>')
            z.writestr(f"xl/worksheets/s{i}.xml", f"<worksheet {NS}><sheetData>" + "".join(
                f'<row r="{n}">{"".join(v)}</row>' for n, v in sorted(rows.items())) + "</sheetData></worksheet>")
    return out.getvalue()


def num(value):
    return f"><v>{value}</v>"


def formula(text, saved=None, attributes=""):
    return f"><f{attributes}>{text}</f>" + ("" if saved is None else f"<v>{saved}</v>")


def read(data, evaluation_datetime=datetime(2026, 12, 4, 12, 0)):
    notes = {}
    return {n: dict(rows) for n, rows, _ in ooxml.xlsx_sheets(data, 100, 40, notes,
                                                               evaluation_datetime=evaluation_datetime)}, notes["states"]


class Formulas(unittest.TestCase):
    def test_provenance_and_nothing_missing_becomes_zero(self):
        sheets, states = read(workbook({"Data": {
            "A1": num(10), "B1": num(4), "C1": formula("A1*B1"), "D1": formula("A1+B1", 14), "E1": formula("A1+B1", 99),
            "F1": formula('TEXTJOIN(",",TRUE,A1)'), "G1": formula("A1/0"), "H1": formula("A1+Z9"), "I1": formula("F1*2"),
            "J1": formula('IFERROR(A1/0,-1)'), "K1": formula("I1+K1")},
            "Sum": {"A1": formula("SUM(Data!A1:B1)"), "B1": formula("Data!C1+1"), "C1": formula("SUM(Data!F1:F1)")}}))
        row = sheets["Data"][1]
        self.assertEqual(row[2:5], ["40", "14", ooxml.UNAVAILABLE])
        self.assertEqual([row[i] for i in (5, 6, 7, 8, 10)], [ooxml.UNAVAILABLE] * 5)
        self.assertEqual(row[9], "-1")
        self.assertEqual(sheets["Sum"][1], ["14", "41", ooxml.UNAVAILABLE])
        self.assertEqual([states["Data"][1, i] for i in (2, 3, 4)], ["computed", "cached", "unavailable"])

    def test_shared_formulas_lookups_conditions_and_placeholder_zero(self):
        cells = {"A1": num(1), "A2": num(2), "A3": num(3),
                 "B1": formula("A1*$A$3", 0, ' t="shared" si="0" ref="B1:B3"'),
                 "B2": '><f t="shared" si="0"/><v>0</v>', "B3": '><f t="shared" si="0"/>',
                 "C1": formula('SUMIFS(B1:B3,A1:A3,"&gt;=2")'), "C2": formula("INDEX(B1:B3,MATCH(2,A1:A3,0))"),
                 "C3": formula("VLOOKUP(3,A1:B3,2,FALSE)"), "D1": formula("YEAR(DATE(2026,13,1))"),
                 "D2": formula('COUNTIF(A1:A3,"&lt;&gt;2")'), "D3": formula("__import__(1)")}
        sheets, _ = read(workbook({"S": cells}, '<calcPr fullCalcOnLoad="1"/>'))
        self.assertEqual([sheets["S"][r][1] for r in (1, 2, 3)], ["3", "6", "9"])
        self.assertEqual([sheets["S"][r][2] for r in (1, 2, 3)], ["15", "6", "9"])
        self.assertEqual([sheets["S"][r][3] for r in (1, 2, 3)], ["2027", "2", ooxml.UNAVAILABLE])

    def test_saved_errors_and_text_coercion_stay_unavailable(self):
        sheets, _ = read(workbook({"S": {"A1": ' t="inlineStr"><is><t>5</t></is>', "B1": formula("IFERROR(A1*2,0)"),
                                          "C1": ' t="e"><f>1+1</f><v>#REF!</v>', "D1": formula("C1+1")}}))
        self.assertEqual(sheets["S"][1][1:], [ooxml.UNAVAILABLE] * 3)

    def test_formula_errors_propagate_across_cells_and_iferror_catches_them(self):
        sheets, _ = read(workbook({"S": {"A1": formula("1/0"), "B1": formula("IFERROR(A1,99)"),
                                          "C1": formula("A1+1"), "D1": formula('VLOOKUP("missing",A1:A1,1,FALSE)'),
                                          "E1": formula("IFERROR(D1,-1)"),
                                          "F1": formula('DATEVALUE("2025-13-40")'),
                                          "G1": formula("IFERROR(F1,7)"), "H1": formula('VALUE("one")'),
                                          "I1": formula("IFERROR(H1,-1)")}}))
        self.assertEqual(sheets["S"][1], [ooxml.UNAVAILABLE, "99", ooxml.UNAVAILABLE, ooxml.UNAVAILABLE, "-1",
                                          ooxml.UNAVAILABLE, "7", ooxml.UNAVAILABLE, "-1"])

    def test_hand_calculated_workbook_oracle_covers_lookup_dates_text_and_rank(self):
        source = {"A1": ' t="inlineStr"><is><t>north</t></is>', "B1": num(10),
                  "A2": ' t="inlineStr"><is><t>south</t></is>', "B2": num(20),
                  "A3": ' t="inlineStr"><is><t>north</t></is>', "B3": num(30)}
        formulas = {
            "A1": formula('SUMIF(Data!A1:A3,"north",Data!B1:B3)'),
            "B1": formula('COUNTIF(Data!A1:A3,"north")'),
            "C1": formula('SUMIFS(Data!B1:B3,Data!A1:A3,"north")'),
            "D1": formula('VLOOKUP("south",Data!A1:B3,2,FALSE)'),
            "E1": formula('INDEX(Data!B1:B3,MATCH("north",Data!A1:A3,0))'),
            "F1": formula("Data!B1+Data!B2"),
            "G1": formula("YEAR(DATE(2024,2,29))"),
            "H1": formula('DATEVALUE("2025-03-08")'),
            "I1": formula('VALUE("1,234.50")'),
            "J1": formula('TEXT(0.125,"0.0%")'),
            "K1": formula('TEXT(DATE(2024,2,29),"yyyy-mm-dd")'),
            "L1": formula("RANK.EQ(20,Data!B1:B3)"),
            "M1": formula("RANK(20,Data!B1:B3,1)"),
            "N1": formula("TODAY()", 1),
            "O1": formula("NOW()-TODAY()"),
            "P1": formula("2^3^2"),
            "Q1": formula("IFERROR(1/0,99)"),
            "R1": formula("Data!B1+Data!Z99"),
            "S1": formula('IFERROR(VLOOKUP("missing",Data!A1:B3,2,FALSE),-1)'),
            "T1": formula('AVERAGEIF(Data!A1:A3,"north",Data!B1:B3)'),
            "U1": formula('COUNTIFS(Data!A1:A3,"north",Data!B1:B3,">=20")'),
            "V1": formula('MAXIFS(Data!B1:B3,Data!A1:A3,"north")'),
        }
        sheets, states = read(workbook({"Data": source, "Calc": formulas}))
        independently_summed = sum((Decimal(10), Decimal(30)))
        serial = (date(2025, 3, 8) - date(1899, 12, 30)).days
        today_serial = (date(2026, 12, 4) - date(1899, 12, 30)).days
        row = sheets["Calc"][1]
        self.assertEqual(row[:8], [str(independently_summed), "2", "40", "20", "10", "30", "2024", str(serial)])
        self.assertEqual(row[8:16], ["1234.5", "12.5%", "2024-02-29",
                                    "2", "2", str(today_serial), "0.5", "512"])
        self.assertEqual(row[16:], ["99", ooxml.UNAVAILABLE, "-1", "20", "1", "30"])
        self.assertEqual(states["Calc"][1, 13], "computed", "volatile formulas ignore stale saved caches")

    def test_volatile_formula_requires_explicit_evaluation_datetime(self):
        sheets, states = read(workbook({"S": {"A1": formula("TODAY()")}}), evaluation_datetime=None)
        self.assertEqual((sheets["S"][1][0], states["S"][1, 0]), (ooxml.UNAVAILABLE, "unavailable"))

    def test_unavailable_cells_do_not_decide_a_column_type_and_are_named_in_text(self):
        found = tables.file_tables(Path("a.xlsx"), workbook({"S": {
            "A1": ' t="inlineStr"><is><t>Item</t></is>', "B1": ' t="inlineStr"><is><t>Cost</t></is>',
            "A2": num(1), "B2": num(5), "A3": num(2), "B3": formula('INDIRECT("A1")')}}))
        self.assertEqual(found[0]["columns"][1]["type"], "number")
        self.assertIn("Cost unavailable", list(tables.passages(found))[1][1])


class Disclosure(unittest.TestCase):
    def test_definitive_formula_gap_is_terminal_and_is_not_recalculated(self):
        loop = agent_loop.Loop(Path("none.sqlite"), web=False)
        gap = {"status": "abstained", "answer": "A required formula value is unavailable.",
               "reason": "formula_unavailable", "sources": []}
        with patch.object(agent, "data_answer", return_value=gap) as calculate:
            first = loop.use("table_calculation", {"question": "sum cost"}, "sum cost")
            again = loop.use("table_calculation", {"question": "sum cost"}, "sum cost")
        self.assertEqual(first, again)
        calculate.assert_called_once()

    @unittest.skipUnless(find_spec("langchain"), "LangChain agent runtime is not installed in this WSL image")
    def test_harness_stops_before_another_paid_step_after_terminal_gap(self):
        from types import SimpleNamespace
        from me4_voice import harness

        loop = agent_loop.Loop(Path("none.sqlite"), web=False)
        loop.definitive_unavailable = {"status": "abstained", "answer": "No trustworthy formula result.",
                                       "reason": "formula_unavailable", "sources": []}
        guard = harness.SwiftGuards(loop, "sum cost", harness.perf_counter(), {"tokens": 0})
        request = SimpleNamespace(tool_call={"id": "c1", "name": "table_calculation"})
        message = SimpleNamespace(content='{}')
        with self.assertRaises(harness.DefinitiveUnavailable):
            guard.wrap_tool_call(request, lambda _: message)

    def test_an_agent_answer_keeps_what_the_table_said_about_computed_values(self):
        note = "Swift computed Cost from the workbook's formulas, which had no saved result."
        loop = agent_loop.Loop(Path("none.sqlite"), web=False)
        result = {"status": "answered", "answer": "Total 5.", "sources": [{"path": "a.xlsx", "locator": "x", "quote": "sum"}],
                  "provenance": note}
        with patch.object(agent, "data_answer", return_value=result):
            loop.use("table_calculation", {"question": "total cost"}, "total cost")
        finished = loop.finish("answered", "The total is 5.", None, 0.0, [], 0.0, 1)
        self.assertTrue(finished["answer"].endswith(note))


class DirectAggregation(unittest.TestCase):
    def test_simple_sum_runs_with_no_planner_and_keeps_original_source(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "values.csv"
            source.write_text("Amount\n1\n2\n3\n", encoding="utf-8")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            with sqlite3.connect(":memory:") as db:
                db.executescript(tables.SCHEMA)
                columns = [{"name": "Amount", "type": "number", "nulls": 0, "examples": ["1", "2"],
                            "distinct": 3}]
                db.execute("INSERT INTO data_tables VALUES(?,?,?,?,?,?,?,?)",
                           ("table-1", str(source), digest, None, 1, json.dumps(columns), 3, 0))
                db.executemany("INSERT INTO data_rows VALUES(?,?,?)",
                               [("table-1", row, json.dumps([value])) for row, value in enumerate(("1", "2", "3"), 2)])
                with patch.object(tables.openrouter, "request_completion", side_effect=AssertionError("planner called")) as model:
                    result = tables.answer(db, "sum Amount")
                    count = tables.answer(db, "How many rows in values.csv?")
                    formula_source = Path(root) / "missing.xlsx"
                    formula_source.write_bytes(b"synthetic indexed source")
                    formula_digest = hashlib.sha256(formula_source.read_bytes()).hexdigest()
                    formula_columns = [{"name": "Cost", "type": "number", "nulls": 0, "examples": [],
                                        "distinct": 1}]
                    db.execute("INSERT INTO data_tables VALUES(?,?,?,?,?,?,?,?)",
                               ("table-2", str(formula_source), formula_digest, "Sheet1", 1,
                                json.dumps(formula_columns), 1, 0))
                    db.execute("INSERT INTO data_rows VALUES(?,?,?)",
                               ("table-2", 2, json.dumps([ooxml.UNAVAILABLE])))
                    unavailable = tables.answer(db, "sum Cost")
        self.assertEqual(result["calculation"]["results"][0]["value"], "6")
        self.assertEqual(result["sources"][0]["path"], str(source))
        self.assertEqual(count["calculation"]["results"][0]["value"], "3")
        self.assertEqual((unavailable["status"], unavailable["reason"]), ("abstained", "formula_unavailable"))
        model.assert_not_called()


class Packaging(unittest.TestCase):
    def test_long_word_tables_keep_their_header_row(self):
        w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        row = lambda a, b: f"<w:tr><w:tc><w:p><w:r><w:t>{a}</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>{b}</w:t></w:r></w:p></w:tc></w:tr>"
        out = BytesIO()
        with ZipFile(out, "w") as z:
            z.writestr("word/document.xml", f"<w:document {w}><w:body><w:tbl>{row('Site', 'Orders')}"
                       + "".join(row(f"S{n}", n) for n in range(40)) + "</w:tbl></w:body></w:document>")
        chunks = list(ooxml.docx_chunks(out.getvalue()))
        self.assertTrue(all(text.startswith("Site | Orders") for _, text in chunks))
        self.assertEqual(chunks[1][0], "table 1, rows 26–41")

    def test_system_leftovers_are_not_documents(self):
        for parts in (["__MACOSX", "a.xlsx"], ["x", "~$a.docx"], ["Thumbs.db"]):
            self.assertTrue(zip_intake.system_metadata(parts), parts)
        self.assertFalse(zip_intake.system_metadata(["reports", "a.xlsx"]))


if __name__ == "__main__":
    unittest.main()
