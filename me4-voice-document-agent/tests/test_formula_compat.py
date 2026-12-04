"""Excel compatibility cases with hand-worked expected values (synthetic data)."""
from datetime import date
import unittest

from test_office_formulas import formula, num, read, workbook
from me4_voice import ooxml, tables, xlsx_formula


def text(value):
    return f' t="inlineStr"><is><t>{value}</t></is>'


class FormulaCompatibility(unittest.TestCase):
    def test_text_dates_follow_excel_and_are_disclosed(self):
        # Evaluated 2026-12-04. Excel: text > any number, so A1<TODAY() is FALSE; A1-TODAY() converts the ISO date.
        status = 'IF(A1&lt;TODAY(),"Expired",IF(A1-TODAY()&lt;=7,"Critical","OK"))'
        sheets, _ = read(workbook({"S": {"A1": text("2026-12-01"), "B1": formula(status), "C1": formula("A1-TODAY()"),
                                          "D1": formula("A1&gt;999999"), "E1": text("5"), "F1": formula("E1*2"),
                                          "G1": formula('"b"&gt;"A"')}}))
        self.assertEqual(sheets["S"][1][1:4], ["Critical", "-3", "TRUE"])
        self.assertEqual(sheets["S"][1][5:], [ooxml.UNAVAILABLE, "TRUE"])  # other text is still not converted
        data = workbook({"S": {"A1": text("Expiry"), "B1": text("State"), "A2": text("2026-12-01"),
                               "B2": formula('IF(A2&lt;TODAY(),"old","new")')}})
        found = tables.file_tables(__import__("pathlib").Path("x.xlsx"), data)
        self.assertIn("comparing a date stored as text", list(tables.passages(found))[0][1])

    def test_counts_over_text_dated_results_carry_the_note(self):
        data = workbook({"S": {"A1": text("Expiry"), "B1": text("State"), "C1": text("Old count"), "A2": text("2020-01-01"),
                               "B2": formula('IF(A2&lt;TODAY(),"old","new")'), "C2": formula('COUNTIF(B2:B2,"old")')}})
        table = tables.file_tables(__import__("pathlib").Path("x.xlsx"), data)[0]
        self.assertEqual(table["rows"][0][1][1:], ["new", "0"])
        self.assertIn("comparing a date", tables.provenance(table, {"column": "Old count", "compare_column": "",
                      "across": [], "return_columns": [], "filters": []}, [2]))

    def test_large_small_blank_text_and_sumproduct_headers(self):
        cells = {"A1": text("Qty"), "A2": num(5), "A3": num(9), "A4": num(2),
                 "B1": text("Price"), "B2": num(10), "B3": num(1), "B4": num(4),
                 "C1": formula("LARGE(A:A,1)"), "C2": formula("LARGE(A:A,2)"), "C3": formula("SMALL(A:A,1)"),
                 "C4": formula("LARGE(A:A,4)"), "D1": formula("SUMPRODUCT(A:A,B:B)"),
                 "D2": formula('IF(Z9="","",Z9-1)'), "D3": formula('IF(D2="","pending",D2)'),
                 "D4": formula("Z9+1"), "E1": formula("Z9=0")}
        sheets, _ = read(workbook({"S": cells}))
        row = sheets["S"]
        self.assertEqual([row[r][2] for r in (1, 2, 3)], ["9", "5", "2"])
        self.assertEqual(row[4][2], ooxml.UNAVAILABLE)
        self.assertEqual(row[1][3], str(5 * 10 + 9 * 1 + 2 * 4))
        self.assertEqual((row[3][3], row[4][3], row[1][4]), ("pending", ooxml.UNAVAILABLE, ooxml.UNAVAILABLE))

    def test_repeated_lookups_stay_within_the_step_budget(self):
        rows, cells, found = 800, {}, {}
        for i in range(1, rows + 1):
            for column in "ABCDEFGHIJ":
                cells[("Data", i, "ABCDEFGHIJ".index(column))] = xlsx_formula.Decimal(i)
        values = {(r, c): v for (_, r, c), v in cells.items()}
        formulas = {("Calc", n, 0): f"VLOOKUP({n},Data!A1:J{rows},10,FALSE)" for n in range(1, 601)}
        book = xlsx_formula.Workbook({"Data": values, "Calc": {}}, formulas, {})
        self.assertEqual([book.result(("Calc", n, 0)) for n in (1, 300, 600)],
                         [("computed", n) for n in (1, 300, 600)])
        self.assertTrue(all(book.result(key)[0] == "computed" for key in formulas))
        self.assertLess(book.steps, xlsx_formula.MAX_STEPS)


if __name__ == "__main__":
    unittest.main()
