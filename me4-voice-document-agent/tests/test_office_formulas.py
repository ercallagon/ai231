"""Spreadsheet formulas, provenance, unavailable values, native charts, long Word tables and system files (synthetic)."""
from io import BytesIO
from pathlib import Path
import unittest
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


def read(data):
    notes = {}
    return {n: dict(rows) for n, rows, _ in ooxml.xlsx_sheets(data, 100, 20, notes)}, notes["states"]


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

    def test_unavailable_cells_do_not_decide_a_column_type_and_are_named_in_text(self):
        found = tables.file_tables(Path("a.xlsx"), workbook({"S": {
            "A1": ' t="inlineStr"><is><t>Item</t></is>', "B1": ' t="inlineStr"><is><t>Cost</t></is>',
            "A2": num(1), "B2": num(5), "A3": num(2), "B3": formula("NOW()")}}))
        self.assertEqual(found[0]["columns"][1]["type"], "number")
        self.assertIn("Cost unavailable", list(tables.passages(found))[1][1])


class Disclosure(unittest.TestCase):
    def test_an_agent_answer_keeps_what_the_table_said_about_computed_values(self):
        note = "Swift computed Cost from the workbook's formulas, which had no saved result."
        loop = agent_loop.Loop(Path("none.sqlite"), web=False)
        result = {"status": "answered", "answer": "Total 5.", "sources": [{"path": "a.xlsx", "locator": "x", "quote": "sum"}],
                  "provenance": note}
        with patch.object(agent, "data_answer", return_value=result):
            loop.use("table_calculation", {"question": "total cost"}, "total cost")
        finished = loop.finish("answered", "The total is 5.", None, 0.0, [], 0.0, 1)
        self.assertTrue(finished["answer"].endswith(note))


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
