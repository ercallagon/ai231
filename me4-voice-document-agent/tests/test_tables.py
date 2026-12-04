"""DOCX/XLSX/CSV ingestion and exact table answers (provider doubles only)."""

from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from time import perf_counter
import tracemalloc
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))

from office_fixtures import docx, paragraph, table, xlsx  # noqa: E402
from me4_voice import agent, ooxml, tables, zip_intake  # noqa: E402
from me4_voice.index import ingest, retrieve  # noqa: E402
from me4_voice.progressive import publish_native  # noqa: E402

LEDGER = ("record,region,category,approval,units,price\n1,North,Foam,approved,12,1.10\n2,North,Foam,pending,120,0.20\n"
          "3,South,Foam,approved,200,\n4,South,Valve,approved,7,3.30\n5,North,Valve,approved,,0.10\n"
          "6,North,Valve,rejected,n/a,2.00\n")
SALES = {"Q3": [(1, ["Region", "Month", "Revenue", "Closed", "Note"]),
                (2, ["North", ("date", 45474), 1200.5, True, None]),
                (3, ["South", ("date", 45505), 0.1, False, ("inline", "late order")]),
                (5, ["North", ("date", 45536), 0.2, True, ("error", "#DIV/0!")])],
         "Hidden": [(1, ["secret"]), (2, ["value"])]}


def plan(**values):
    body = {"abstain": False, "table": "", "operation": "sum", "column": "", "filters": [], "group_by": "", "compare_column": "", "across": []} | values
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(body)}}], "usage": {"cost": 0.0001}}, 3.0


class Corpus(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "docs"
        self.root.mkdir()
        (self.root / "ledger.csv").write_text(LEDGER)
        (self.root / "sales.xlsx").write_bytes(xlsx(SALES, hidden={"Hidden"}))
        (self.root / "handbook.docx").write_bytes(docx(
            paragraph("Field handbook", "Title") + paragraph("Restart", "Heading1")
            + paragraph("Wait 41 seconds before restart.", deleted="Wait 30 seconds.")
            + paragraph("", alt="Wiring diagram: red lead to terminal B")
            + paragraph("Parts", "Heading2") + table([["Part", "Count"], ["Valve", "4"]])))
        (self.root / "broken.xlsx").write_bytes(b"PK\x03\x04 not a workbook")
        (self.root / "bomb.docx").write_bytes(docx(paragraph("x"), doctype=True))
        self.db_path = Path(self.tmp.name) / "documents.sqlite"
        with closing(sqlite3.connect(self.db_path)) as db:
            self.report = ingest(db, self.root)

    def ask(self, question, **values):
        with patch.object(tables.openrouter, "request_completion", return_value=plan(**values)) as model, \
                closing(sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)) as db:
            result = tables.answer(db, question)
        self.sent = json.loads(model.call_args[0][1]) if model.call_args else None
        return result

    def test_min_and_max_name_the_records_that_hold_them_with_filters_and_ties(self):
        import csv
        import io

        rows = list(csv.DictReader(io.StringIO(LEDGER)))  # independent ground truth from the raw CSV
        ledger = self.table_id("ledger.csv")

        def holders(op, column, keep=lambda row: True):
            picked = [(n, row) for n, row in enumerate(rows, 2)
                      if keep(row) and row[column].replace(".", "", 1).isdigit()]  # numeric cells only
            best = (max if op == "max" else min)(float(row[column]) for _, row in picked)
            return [(n, row) for n, row in picked if float(row[column]) == best]

        top = holders("max", "units")
        result = self.ask("Which record ordered the most units, and in which region?", table=ledger, operation="max",
                          column="units", return_columns=["record", "region"])
        n, row = top[0]
        self.assertIn(f"It is in row {n}: record {row['record']}; region {row['region']}.", result["answer"])
        self.assertIn(f"rows {n}", result["sources"][0]["locator"])
        north = holders("min", "price", lambda row: row["region"] == "North")
        result = self.ask("What is the cheapest North item and its category?", table=ledger, operation="min",
                          column="price", filters=[{"column": "region", "op": "eq", "value": "North"}],
                          return_columns=["category"])
        self.assertTrue(all(f"row {n}: category {row['category']}" in result["answer"] for n, row in north))
        tied = holders("max", "units", lambda row: row["category"] == "Foam")
        result = self.ask("Which Foam records have the most units?", table=ledger, operation="max", column="units",
                          filters=[{"column": "category", "op": "eq", "value": "Foam"}], return_columns=["record"])
        self.assertTrue(all(f"row {n}: record {row['record']}" in result["answer"] for n, row in tied))
        if len(tied) > 1:
            self.assertIn(f"{len(tied)} rows share it", result["answer"])
        self.assertEqual(self.ask("Biggest order?", table=ledger, operation="max", column="units",
                                  return_columns=["nope"])["reason"], "plan_refused")
        plain = self.ask("Most units?", table=ledger, operation="max", column="units")
        self.assertNotIn("row", plain["answer"].split("(")[0])  # a value-only question stays value-only

    def test_a_plan_that_drops_a_stated_category_is_replanned_once_then_refused(self):
        # Corvane on the Pi 2026-12-02: "What budget was approved for the Esker Lane pilot?" summed the pilot's one
        # row, whose status is proposed, in 2 of 3 plans.
        ledger = self.table_id("ledger.csv")
        dropped = plan(table=ledger, column="units", filters=[{"column": "region", "op": "eq", "value": "North"}])
        kept = plan(table=ledger, column="units", filters=[{"column": "region", "op": "eq", "value": "North"},
                                                            {"column": "approval", "op": "eq", "value": "approved"}])
        question = "How many units were approved in the North region?"
        for replies, status, calls in (([dropped, kept], "answered", 2), ([dropped, dropped], "abstained", 2),
                                       ([kept], "answered", 1)):
            with patch.object(tables.openrouter, "request_completion", side_effect=replies) as model, \
                    closing(sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)) as db:
                result = tables.answer(db, question)
            self.assertEqual((result["status"], model.call_count), (status, calls))
            if calls == 2:
                self.assertIn("approval is approved", json.loads(model.call_args_list[1][0][1])["feedback"])
            if status == "abstained":
                self.assertEqual(result["reason"], "dropped_condition")
        self.assertIn("dropped_condition", agent.ESCALATE["data"], "the documents may still hold the answer")

    def table_id(self, name, sheet=None):
        with closing(sqlite3.connect(self.db_path)) as db:
            return db.execute("SELECT id FROM data_tables WHERE path LIKE ? AND coalesce(sheet,'')=?",
                              (f"%{name}", sheet or "")).fetchone()[0]


STATEMENT = {"Balance": [(1, ["Harbor Bank and Subsidiaries"]), (2, ["Corporate balance sheet ($ in millions)"]),
                         (4, ["Line item", 2024, 2023, "% Change"]),
                         (5, ["Selected data (average)"]), (6, ["Total assets", 652024, 619002, 5]),
                         (7, ["Total deposits", 98845, 95825, 3]),
                         (8, ["Selected data (period-end)"]), (9, ["Total assets", 633799, 674075, -6]),
                         (10, ["Total deposits", 59708, 124294, -52])]}


class StatementTests(unittest.TestCase):
    """Financial statements put titles above the header and section headings between rows."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name) / "docs"
        root.mkdir()
        (root / "statements.xlsx").write_bytes(xlsx(STATEMENT))
        self.db_path = Path(self.tmp.name) / "documents.sqlite"
        with closing(sqlite3.connect(self.db_path)) as db:
            ingest(db, root)
            self.table = tables.catalog(db)[0]
            self.text = "\n".join(row[0] for row in db.execute("SELECT text FROM evidence ORDER BY locator"))

    def ask(self, question, **values):
        body = {"table": self.table["id"], "operation": "list", "column": "2024"} | values
        with patch.object(tables.openrouter, "request_completion", return_value=plan(**body)), \
                closing(sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)) as db:
            return tables.answer(db, question)

    def test_title_rows_are_not_the_header_and_section_rows_label_the_rows_beneath(self):
        self.assertEqual(self.table["header_row"], 4)
        self.assertEqual([c["name"] for c in self.table["columns"]], ["Line item", "2024", "2023", "% Change", "Section"])
        self.assertEqual(self.table["row_count"], 4, "section headings are not data rows")
        self.assertIn("Harbor Bank and Subsidiaries. Corporate balance sheet ($ in millions). 4 data rows.", self.text)
        self.assertIn("row 9: Line item Total assets; 2024 633799; 2023 674075; % Change -6; Section Selected data "
                      "(period-end)", self.text)

    def test_a_lookup_that_matches_rows_in_different_sections_reports_each_section(self):
        both = self.ask("What were total assets in 2024?", operation="sum",
                        filters=[{"column": "Line item", "op": "eq", "value": "Total assets"}])
        self.assertEqual(both["answer"], "The total of 2024 where Line item is Total assets, by Section: Selected data "
                         "(average): 652024 (1 rows); Selected data (period-end): 633799 (1 rows).",
                         "never 1285823: the average and period-end rows are different measures")
        chosen = self.ask("What were period-end total assets in 2024?",
                          filters=[{"column": "Line item", "op": "eq", "value": "Total assets"},
                                   {"column": "Section", "op": "contains", "value": "period-end"}])
        self.assertEqual(chosen["answer"], "The values of 2024 where Line item is Total assets and Section contains "
                         "period-end is 633799 (row 9) (1 matching row).")
        # Live round 5: the planner left out the section the user named; a word only one heading has picks it.
        for question in ("What were total assets at the end of 2024?", "What were period-end total assets in 2024?"):
            named = self.ask(question, filters=[{"column": "Line item", "op": "eq", "value": "Total assets"}])
            self.assertEqual(named["answer"], "The values of 2024 where Line item is Total assets and Section is "
                             "Selected data (period-end) is 633799 (row 9) (1 matching row).")
        for question in ("What were the average total assets in 2024?", "What was the total of total assets in 2024?"):
            either = self.ask(question, filters=[{"column": "Line item", "op": "eq", "value": "Total assets"}])
            self.assertIn("(average): 652024", either["answer"], "a calculation word never picks a section")
        one_section = self.ask("Sum of 2024 in the average section", operation="sum",
                               filters=[{"column": "Section", "op": "contains", "value": "average"}])
        self.assertEqual(one_section["calculation"]["results"][0]["value"], "750869")

    def test_a_change_between_two_columns_is_exact_per_row_and_names_each_section(self):
        one = self.ask("By how much did period-end total deposits change from 2023 to 2024?", operation="change",
                       column="2024", compare_column="2023",
                       filters=[{"column": "Line item", "op": "eq", "value": "Total deposits"},
                                {"column": "Section", "op": "contains", "value": "period-end"}])
        self.assertEqual(one["answer"], "From 2023 to 2024 where Line item is Total deposits and Section contains "
                         "period-end, Total deposits (Selected data (period-end)): a decrease of 64586 (51.96%), from "
                         "124294 to 59708 (row 10).")
        self.assertEqual((one["sources"][0]["quote"], one["calculation"]["results"][0]["value"]),
                         ("2024 - 2023 where Line item is Total deposits and Section contains period-end over 1 of 4 "
                          "rows", "-64586"))
        named = self.ask("By how much did period-end total deposits change from 2023 to 2024?", operation="change",
                         column="2024", compare_column="2023",
                         filters=[{"column": "Line item", "op": "eq", "value": "Total deposits"}])
        self.assertEqual(named["calculation"]["results"][0]["value"], "-64586")
        self.assertEqual(len(named["calculation"]["results"]), 1)
        both = self.ask("How did total assets change from 2023 to 2024?", operation="change", column="2024",
                        compare_column="2023", filters=[{"column": "Line item", "op": "eq", "value": "Total assets"}])
        self.assertEqual(both["answer"], "From 2023 to 2024 where Line item is Total assets, Total assets (Selected "
                         "data (average)): an increase of 33022 (5.33%), from 619002 to 652024 (row 6); Total assets "
                         "(Selected data (period-end)): a decrease of 40276 (5.98%), from 674075 to 633799 (row 9).")
        for values in ({"compare_column": "2024"}, {"compare_column": "Line item"}, {"compare_column": "Missing"}):
            refused = self.ask("Change in total assets", operation="change", column="2024", **values)
            self.assertEqual((refused["status"], refused["reason"]), ("abstained", "plan_refused"), values)

    def test_a_total_or_average_across_columns_is_exact_per_row(self):
        # Live round 4: "average comprehensive income over 2022 to 2024" had no table operation, so the data route
        # refused and the agent loop took 9-10 s and 7 model calls.
        mean = self.ask("What were average period-end total assets over 2023 and 2024?", operation="row_average",
                        column="", across=["2023", "2024"],
                        filters=[{"column": "Line item", "op": "eq", "value": "Total assets"},
                                 {"column": "Section", "op": "contains", "value": "period-end"}])
        self.assertEqual(mean["answer"], "The average of 2023 and 2024 where Line item is Total assets and Section "
                         "contains period-end: Total assets (Selected data (period-end)): 653937 (674075 + 633799, "
                         "divided by 2; row 9).")
        self.assertEqual(mean["sources"][0]["quote"], "row_average(2023, 2024) where Line item is Total assets and "
                         "Section contains period-end over 1 of 4 rows")
        total = self.ask("Total deposits on average over both years", operation="row_sum", across=["2024", "2023"],
                         filters=[{"column": "Line item", "op": "eq", "value": "Total deposits"}])
        self.assertEqual([r["value"] for r in total["calculation"]["results"]][1:], [str(59708 + 124294)])
        self.assertEqual(len(total["calculation"]["results"]), 2, "each section's row, never summed together")
        for values in ({"across": ["2024"]}, {"across": ["2024", "2024"]}, {"across": ["2024", "Line item"]},
                       {"across": ["2024", "Missing"]}, {"across": ["2024", "2023"], "group_by": "Section"},
                       {"across": ["2024", "2023"], "column": "% Change"}):
            refused = self.ask("Average of total assets", operation="row_average", **values)
            self.assertEqual((refused["status"], refused["reason"]), ("abstained", "plan_refused"), values)

    def test_a_section_ends_at_its_total_row_and_the_planner_sees_every_row_label(self):
        rows = [(1, ["Item", "2024", "2023"]), (2, ["Net income", "19965", "19029"]),
                (3, ["Other income, after tax:"]), (4, ["Debt securities", "-292", "1271"]),
                (5, ["Other", "-196", "34"]), (6, ["Other income, after tax", "-596", "1784"]),
                *[(7 + i, [f"Line {i}", str(i), str(i)]) for i in range(8)],
                (15, ["Wells Fargo comprehensive income", "19126", "20924"])]
        table = tables.build_table(rows, False)
        self.assertEqual([cells[-1] for _, cells in table["rows"][:5]],
                         [None, "Other income, after tax:", "Other income, after tax:", "Other income, after tax:", None],
                         "the section's total row closes it")
        with closing(sqlite3.connect(":memory:")) as db:
            tables.store(db, Path("/x/income.csv"), "d", [table], lambda locator: "T1")
            stored = tables.catalog(db)[0]
            self.assertNotIn("Wells Fargo comprehensive income", stored["columns"][0]["examples"])
            self.assertEqual(tables.row_labels(db, stored, 0)[-1], "Wells Fargo comprehensive income")
            self.assertIsNone(tables.row_labels(db, stored, 1), "only the label column, never figures")

    def test_a_plain_csv_keeps_its_first_row_header_and_gets_no_section_column(self):
        rows = [(1, ["Region", "Units", "Price"]), (2, ["North", "4", "1.5"]), (3, ["South", None, None]),
                (4, ["East", "2", "3"]), (5, ["South", "5", "1"])]
        table = tables.build_table(rows, False)
        self.assertEqual(([c["name"] for c in table["columns"]], len(table["rows"])),
                         (["Region", "Units", "Price"], 4), "a sparse data row repeats a data label: still data")
        dated = tables.build_table([(1, ["Day", "Units", "Price"]), (2, ["2024-07-01", None, None]),
                                    (3, ["2024-07-02", "4", "1"])], False)
        self.assertEqual(len(dated["columns"]), 3, "a date or number alone is a sparse row, not a heading")
        flat = tables.build_table([(1, ["Region", "Units"]), (2, ["North", "4"]), (3, ["South", None])], False)
        self.assertEqual([c["name"] for c in flat["columns"]], ["Region", "Units"], "two columns: never a section")
        single = tables.build_table([(1, ["Only a title"]), (2, ["sample", "17"])], False)
        self.assertEqual(single["header_row"], 1, "a title with one row under it is not stripped")


class IngestTests(Corpus):
    def test_partial_ingestion_keeps_good_files_and_reports_malformed_ones(self):
        self.assertEqual(self.report["files_indexed"], 3)
        self.assertEqual(sorted((s["path"], s["reason"]) for s in self.report["skipped"]),
                         [("bomb.docx", "ValueError"), ("broken.xlsx", "BadZipFile")])
        with closing(sqlite3.connect(self.db_path)) as db:
            db.row_factory = sqlite3.Row
            locators = {(Path(r["path"]).name, r["locator"]): r["text"] for r in db.execute("SELECT * FROM evidence")}
            sheets = [r["sheet"] for r in db.execute("SELECT sheet FROM data_tables ORDER BY sheet")]
            hits = retrieve(db, "late order South")
        self.assertEqual(sheets, [None, "Q3"], "hidden sheets are not indexed")
        self.assertEqual(locators[("handbook.docx", "Field handbook / Restart (paragraph 3)")],
                         "Wait 41 seconds before restart.")
        self.assertIn(("handbook.docx", "Field handbook / Restart / image 1 (paragraph 4)"), locators)
        self.assertEqual(locators[("handbook.docx", "Field handbook / Restart / Parts (table 1, rows 1–2)")],
                         "Part | Count\nValve | 4")
        self.assertNotIn("30 seconds", " ".join(locators.values()), "deleted revisions are not content")
        self.assertEqual(locators[("sales.xlsx", "sheet Q3, rows 2–5")].splitlines()[1],
                         "row 3: Region South; Month 2024-08-01; Revenue 0.1; Closed FALSE; Note late order")
        self.assertEqual((Path(hits[0]["path"]).name, hits[0]["locator"]), ("sales.xlsx", "sheet Q3, rows 2–5"))
        self.assertIn("price (number)", locators[("ledger.csv", "columns")])

    def test_single_row_sheets_stay_searchable_text(self):
        # Shaped like the Harbor packet's Excel file: A1 "sample", B1 17.
        found = tables.file_tables(Path("Inspection.xlsx"), xlsx({"Sheet1": [(1, ["sample", 17])]}))
        self.assertEqual(list(tables.passages(found)), [("sheet Sheet1, row 1", "sample | 17")])

    def test_cell_types_dates_and_errors_are_read_exactly(self):
        name, rows, cut = next(ooxml.xlsx_sheets(xlsx(SALES), 100, 10))
        self.assertEqual((name, cut), ("Q3", False))
        self.assertEqual(rows[1:], [(2, ["North", "2024-07-01", "1200.5", "TRUE"]),
                                    (3, ["South", "2024-08-01", "0.1", "FALSE", "late order"]),
                                    (5, ["North", "2024-09-01", "0.2", "TRUE", ooxml.UNAVAILABLE])])
        _, rows, _ = next(ooxml.xlsx_sheets(xlsx({"S": [(1, ["d"]), (2, [("date", 0)])]}, date1904=True), 10, 10))
        self.assertEqual(rows[1][1], ["1904-01-01"])
        with self.assertRaises(ValueError):
            list(ooxml.docx_chunks(docx(paragraph("x"), doctype=True)))


class AnswerTests(Corpus):
    def test_unambiguous_unfiltered_aggregate_skips_the_planner_call(self):
        with patch.object(tables.openrouter, "request_completion", side_effect=AssertionError("planner called")) as model, \
                closing(sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)) as db:
            result = tables.answer(db, "sum Revenue")
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["calculation"]["results"][0]["value"], "1200.8")
        self.assertEqual(Path(result["sources"][0]["path"]).name, "sales.xlsx")
        model.assert_not_called()

    def test_exact_totals_with_filters_nulls_and_non_numeric_values(self):
        ledger = self.table_id("ledger.csv")
        result = self.ask("How many units did North order?", table=ledger, column="units",
                          filters=[{"column": "region", "op": "eq", "value": "north"}])
        self.assertEqual(result["answer"], "The total of units where region is north is 132 (4 matching rows; "
                         "1 empty value skipped; 1 non-numeric value excluded (row 7)).")
        self.assertEqual(result["sources"][0]["locator"], "rows 2–3, 6–7, column units")
        self.assertEqual(result["calculation"]["rows"], [2, 3, 6, 7])
        sales = self.table_id("sales.xlsx", "Q3")
        result = self.ask("Total Q3 revenue", table=sales, column="Revenue")
        self.assertEqual(result["calculation"]["results"][0]["value"], "1200.8", "no binary floating point drift")
        self.assertEqual(result["sources"][0]["locator"], "sheet Q3, rows 2–3, 5, column Revenue")
        self.assertNotIn("North", json.dumps(self.sent["tables"][0]["columns"][2]), "only that column's own examples")

    def test_a_table_that_never_mentions_the_subject_abstains_instead_of_answering(self):
        # Pi 2026-11-27: "cutoff for Kelp packing" was answered as "the maximum of Week where Block is North".
        ledger = self.table_id("ledger.csv")
        result = self.ask("When is the North region cutoff for Kelp packing?", table=ledger, operation="max",
                          column="units", filters=[{"column": "region", "op": "eq", "value": "North"}])
        self.assertEqual((result["status"], result["reason"], result["calculation"]["missing"]),
                         ("abstained", "subject_not_in_table", ["Kelp"]))
        self.assertIn("ledger.csv doesn't mention Kelp", result["answer"])
        self.assertIn("subject_not_in_table", agent.ESCALATE["data"], "the documents may still hold the answer")
        for question, values in {  # subjects found in cells, column names or the sheet still answer
                "How many approved Foam units are in the North region?": dict(
                    column="units", filters=[{"column": "category", "op": "eq", "value": "Foam"},
                                             {"column": "approval", "op": "eq", "value": "approved"},
                                             {"column": "region", "op": "eq", "value": "North"}]),
                "Total Q3 Revenue for North": dict(table=self.table_id("sales.xlsx", "Q3"), column="Revenue",
                                                   filters=[{"column": "Region", "op": "eq", "value": "North"}])}.items():
            with self.subTest(question):
                self.assertEqual(self.ask(question, **({"table": ledger} | values))["status"], "answered")

    def test_groups_dates_lookups_and_counts(self):
        ledger = self.table_id("ledger.csv")
        result = self.ask("Average price per category", table=ledger, operation="average", column="price",
                          group_by="category")
        self.assertEqual(result["answer"], "The average of price, by category: Foam: 0.65 (3 rows; 1 empty value "
                         "skipped); Valve: 1.8 (3 rows).")
        sales = self.table_id("sales.xlsx", "Q3")
        result = self.ask("Revenue after July", table=sales, operation="list", column="Revenue",
                          filters=[{"column": "Month", "op": "gt", "value": "2024-07-31"}])
        self.assertEqual(result["answer"], "The values of Revenue where Month > 2024-07-31 is 0.1 (row 3); 0.2 (row 5) "
                         "(2 matching rows).")
        result = self.ask("How many approved records?", table=ledger, operation="count", column="",
                          filters=[{"column": "approval", "op": "eq", "value": "approved"}])
        self.assertEqual(result["calculation"]["results"][0]["value"], "4")
        # Repeated eq filters on one column mean either value (overnight 2026-12-04, long-format comparisons).
        result = self.ask("Average price for Foam versus Valve", table=ledger, operation="average", column="price",
                          group_by="category", filters=[{"column": "category", "op": "eq", "value": "Foam"},
                                                        {"column": "category", "op": "eq", "value": "Valve"}])
        self.assertEqual(result["status"], "answered")
        self.assertIn("Foam: 0.65", result["answer"])
        self.assertIn("Valve: 1.8", result["answer"])
        # The change between two rows picked by two values of one column, in the question's from-to order.
        result = self.ask("How did units change from record 1 to record 4?", table=ledger, operation="change",
                          column="units", filters=[{"column": "record", "op": "eq", "value": "1"},
                                                   {"column": "record", "op": "eq", "value": "4"}])
        self.assertEqual(result["status"], "answered")
        self.assertIn("a decrease of 5", result["answer"])
        self.assertIn("from 12 to 7", result["answer"])
        result = self.ask("How did units change from record 1 to record 5?", table=ledger, operation="change",
                          column="units", filters=[{"column": "record", "op": "eq", "value": "1"},
                                                   {"column": "record", "op": "eq", "value": "5"}])
        self.assertEqual((result["status"], result["reason"]), ("abstained", "no_numeric_values"))
        # JSON numbers as filter values, and "units compared with units", are the same row change (Pi, 2026-12-04).
        result = self.ask("How did units change from record 1 to record 4?", table=ledger, operation="change",
                          column="units", compare_column="units", filters=[{"column": "record", "op": "eq", "value": 1},
                                                                           {"column": "record", "op": "eq", "value": 4}])
        self.assertEqual(result["status"], "answered")
        self.assertIn("record 1 to 4: a decrease of 5", result["answer"])
        none = self.ask("How many rejected Foam records?", table=ledger, operation="count", column="",
                        filters=[{"column": "approval", "op": "eq", "value": "rejected"},
                                 {"column": "category", "op": "eq", "value": "Foam"}])
        self.assertEqual((none["status"], none["calculation"]["results"][0]["value"]), ("answered", "0"),
                         "a count of zero is still an exact answer")

    def test_invalid_plans_truncated_tables_and_changed_sources_abstain(self):
        ledger = self.table_id("ledger.csv")
        self.assertEqual(self.ask("units", table=ledger, column="weight")["reason"], "plan_refused")
        self.assertEqual(self.ask("units", table=ledger, column="region")["answer"],
                         "region isn't numeric, so it can't be added or averaged.")
        self.assertEqual(self.ask("units", table=ledger, column="units", filters=[
            {"column": "region", "op": "gt", "value": "M"}])["reason"], "plan_refused")
        self.assertEqual(self.ask("units", table="E-unknown", column="units")["reason"], "plan_refused")
        self.assertEqual(self.ask("weather in Paris", table=ledger)["reason"], "no_matching_table")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("UPDATE data_tables SET truncated=1 WHERE id=?", (ledger,))
        # A truncated CSV is read from the verified original, so a grouped answer stays exact.
        result = self.ask("units by region", table=ledger, column="units", group_by="region")
        self.assertEqual(result["status"], "answered")
        self.assertIn("North: 132", result["answer"])
        self.assertIn("South: 207", result["answer"])
        (self.root / "ledger.csv").write_text(LEDGER + "7,South,Foam,approved,1,1\n")
        self.assertEqual(self.ask("units by region", table=ledger, column="units", group_by="region")["reason"], "source_changed_reingest")

    def test_unusable_plan_replies_abstain_instead_of_failing_the_turn(self):
        # Pi overnight 2026-12-04: a rejected plan reached plan.setdefault and the turn failed with HTTP 500.
        for content, finish in (("[]", "stop"), ("{\"abstain\": false", "length")):
            reply = {"choices": [{"message": {"content": content}, "finish_reason": finish}], "usage": {}}
            with patch.object(tables.openrouter, "request_completion", return_value=(reply, 1.0)), \
                    closing(sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)) as db:
                result = tables.answer(db, "Total units in ledger by region")
            self.assertEqual((result["status"], result["reason"]), ("abstained", "plan_invalid"))
            self.assertEqual(result["calculation"]["finish_reason"], finish)

    def test_concurrent_queries_on_read_only_connections_agree(self):
        ledger = self.table_id("ledger.csv")
        with patch.object(tables.openrouter, "request_completion", return_value=plan(
                table=ledger, column="units", filters=[{"column": "category", "op": "eq", "value": "Foam"}])):
            def one(_):
                with closing(sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)) as db:
                    return tables.answer(db, "Foam units by region")["answer"]
            with ThreadPoolExecutor(8) as pool:
                answers = set(pool.map(one, range(32)))
        self.assertEqual(answers, {"The total of units where category is Foam is 332 (3 matching rows)."})

    def test_a_standalone_data_question_keeps_its_own_words_not_the_router_rewrite(self):
        # Corvane on the Pi 2026-12-02: the rewrite carried "FROM" and the subject check refused the plan.
        ledger = self.table_id("ledger.csv")
        planned = []

        def provider(prompt, content, name, schema, max_tokens=1024, **_):
            if name == "swift_route":
                planned.append("routed")
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                    "route": "data", "answer": "", "document_query": "SELECT SUM(units) FROM ledger WHERE region = North",
                    "web_clause": 0, "task_goal": "", "task_publish": False, "task_edit": False})}}]}, 4.0
            planned.append(json.loads(content)["question"])
            return plan(table=ledger, column="units", filters=[{"column": "region", "op": "eq", "value": "North"}])

        question = "Tell me how many units the North region ordered in total."  # goes through the router
        with patch.object(agent.openrouter, "request_completion", side_effect=provider), \
                patch.object(agent, "web_available", return_value=False):
            result = agent.turn(self.db_path, question)
        self.assertEqual((result["route"], result["status"]), ("data", "answered"))
        self.assertEqual(planned, ["routed", question])

    def test_agent_routes_calculations_to_tables_without_sending_cell_values(self):
        ledger = self.table_id("ledger.csv")
        routed = []

        def provider(prompt, content, name, schema, max_tokens=1024, **_):
            if name == "swift_route":
                routed.append(json.loads(content))
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                    "route": "data", "answer": "", "document_query": "Total units ordered in the North region",
                    "web_clause": 0, "task_goal": "", "task_publish": False, "task_edit": False})}}]}, 4.0
            return plan(table=ledger, column="units", filters=[{"column": "region", "op": "eq", "value": "North"}])

        with patch.object(agent.openrouter, "request_completion", side_effect=provider), \
                patch.object(agent, "web_available", return_value=False):
            result = agent.turn(self.db_path, "Tell me how many units the North region ordered in total.")
            self.assertEqual((result["route"], result["status"]), ("data", "answered"))
            self.assertTrue(result["answer"].startswith("The total of units where region is North is 132"))
            # Asked plainly, the table question goes straight to the table executor: no routing call.
            fast = agent.turn(self.db_path, "How many units did the North region order in total?")
        self.assertEqual((fast["route"], fast["answer"], len(routed)), ("data", result["answer"], 1))
        self.assertEqual(fast["fast_route"]["kind"], "data")
        summary = {t["file"]: t for t in routed[0]["indexed_tables"]}
        self.assertEqual(summary["ledger.csv"]["columns"], ["record", "region", "category", "approval", "units", "price"])
        self.assertNotIn("Foam", json.dumps(routed[0]["indexed_tables"]))
        from me4_voice.voice_server import spoken
        self.assertTrue(spoken(result).endswith("That is from ledger, rows 2–3, 6–7, column units."))


class RobustnessTests(unittest.TestCase):
    def test_progressive_table_row_lookup_and_unsupported_turns(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "sales.xlsx").write_bytes(xlsx(SALES, hidden={"Hidden"}))
            (root / "manual.md").write_text("Wait 41 seconds before restart.\n")
            db_path = root / "index.sqlite"
            with closing(sqlite3.connect(db_path)) as db:
                db.row_factory = sqlite3.Row
                publish_native(db, root, {"root": str(root)})
                match = db.execute("SELECT locator, embed FROM progressive_passages WHERE locator LIKE '%rows%'").fetchone()
                self.assertEqual(tuple(match), ("sheet Q3, rows 2–5", 0))
                table_id = db.execute("SELECT id FROM data_tables").fetchone()[0]

            def provider(prompt, content, name, schema, **_):
                question = json.loads(content)["question"]
                if name == "swift_route":
                    return plan_json({"route": "data" if "Q3" in question else "documents", "answer": "",
                                      "document_query": question, "web_clause": 0, "task_goal": "",
                                      "task_publish": False, "task_edit": False})
                if name == "table_query":
                    return plan(table=table_id, operation="list", column="Revenue",
                                filters=[{"column": "Region", "op": "eq", "value": "South"}])
                self.assertEqual(name, "grounded_quotes")
                return plan_json({"abstain": True, "quotes": []})

            def plan_json(body):
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(body)}}]}, 1.0

            with patch.object(agent.openrouter, "request_completion", side_effect=provider):
                found = agent.turn(db_path, "What is the Q3 Revenue for South?", web=False)
                missing_row = agent.turn(db_path, "What is the Q3 Revenue for Kelp?", web=False)
                missing_doc = agent.turn(db_path, "Who signed the restart instruction in manual.md?", web=False)
            self.assertEqual(found["status"], "answered")
            self.assertIn("0.1 (row 3)", found["answer"])
            self.assertEqual(found["sources"][0]["locator"], "sheet Q3, rows 3, column Revenue")
            self.assertEqual([(row["status"], row["sources"]) for row in (missing_row, missing_doc)],
                             [("abstained", []), ("abstained", [])])

    def test_zip_to_progressive_index_restarts_and_replaces_tables(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            archive = base / "packet.zip"
            with ZipFile(archive, "w") as package:
                package.writestr("Packet/ledger.csv", LEDGER)
                package.writestr("Packet/sales.xlsx", xlsx(SALES))
                package.writestr("Packet/handbook.docx", docx(paragraph("Wait 41 seconds before restart.")))
                package.writestr("Packet/broken.docx", b"not a zip")
            report = zip_intake.extract_zip(archive, base / "docs")
            self.assertEqual({f["status"] for f in report["files"]}, {"ready_for_ingest"})
            root = base / "docs"
            db_path = base / "index.sqlite"
            with closing(sqlite3.connect(db_path)) as db:
                db.row_factory = sqlite3.Row
                calls = {"n": 0}
                real = tables.store

                def dies_on_second_table(*args):
                    calls["n"] += 1
                    if calls["n"] == 2:
                        raise KeyboardInterrupt("power loss")
                    return real(*args)

                with patch.object(tables, "store", side_effect=dies_on_second_table), self.assertRaises(KeyboardInterrupt):
                    publish_native(db, root, {"root": str(root)})
                self.assertEqual([db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in (
                    "progressive_sources", "evidence")] + [db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='data_tables'").fetchone()], [0, 0, None],
                    "an interrupted batch leaves nothing half-written")
                self.assertEqual(publish_native(db, root, {"root": str(root)}), (0, 3))
                failed = dict(db.execute("SELECT path, native_error FROM progressive_sources WHERE native_error IS NOT NULL"))
                self.assertEqual(list(failed.values()), ["BadZipFile"])
                self.assertEqual(db.execute("SELECT count(*) FROM data_tables").fetchone()[0], 3)
                (root / "Packet/ledger.csv").write_text("record,units\n1,5\n")
                self.assertEqual(publish_native(db, root, {"root": str(root)})[1], 1)
                columns = [json.loads(r[0]) for r in db.execute(
                    "SELECT columns FROM data_tables WHERE path LIKE '%ledger.csv'")]
                self.assertEqual([[c["name"] for c in cs] for cs in columns], [["record", "units"]])
                (root / "Packet/sales.xlsx").unlink()
                publish_native(db, root, {"root": str(root)})
                self.assertEqual(db.execute("SELECT count(*) FROM data_rows").fetchone()[0], 1)

    def test_large_sheet_is_bounded_in_memory_rows_and_storage(self):
        rows = [(1, ["id", "site", "units"])] + [(n, [n, f"site-{n % 40}", n % 97]) for n in range(2, 20_002)]
        data = xlsx({"Big": rows})
        tracemalloc.start()
        started = perf_counter()
        found = tables.file_tables(Path("big.xlsx"), data)
        parse_s = perf_counter() - started
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        self.assertEqual((len(found[0]["rows"]), found[0]["truncated"]), (20_000, False))
        self.assertLess(peak, 120 * 1024 ** 2, f"peak {peak / 1024 ** 2:.0f} MiB")
        with patch.object(tables, "MAX_ROWS", 5_000):
            cut = tables.file_tables(Path("big.xlsx"), data)[0]
        self.assertEqual((len(cut["rows"]), cut["truncated"]), (5_000, True))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "docs"
            root.mkdir()
            (root / "big.xlsx").write_bytes(data)
            db_path = Path(directory) / "documents.sqlite"
            started = perf_counter()
            with closing(sqlite3.connect(db_path)) as db:
                ingest(db, root)
            ingest_s = perf_counter() - started
            size = os.path.getsize(db_path)
        self.assertLess(size, 30 * 1024 ** 2)
        print(f"\n20k-row XLSX: parse {parse_s:.2f} s, peak {peak / 1024 ** 2:.0f} MiB, ingest {ingest_s:.2f} s, "
              f"index {size / 1024 ** 2:.1f} MiB ({len(data) / 1024:.0f} KiB source)")


if __name__ == "__main__":
    unittest.main()


class DelimiterTests(unittest.TestCase):
    def test_consistent_delimiters_are_detected_without_the_sniffer(self):
        cases = {"semicolon": ('site;note;units\nA;"wet, cold";4\nB;dry;5\n', ";"),
                 "tab": ("site\tunits\nA\t4\nB\t5\n", "\t"),
                 "quoted commas": ('site,note,units\nA,"x; y",4\nB,"p| q",5\n', ",")}
        for label, (text, delimiter) in cases.items():
            with self.subTest(label), patch.object(tables.csv, "Sniffer", side_effect=AssertionError("sniffed")):
                self.assertEqual(tables.sniff(text).delimiter, delimiter)
                self.assertEqual(len(tables.csv_tables(text.encode())[0]["columns"]), text.splitlines()[0].count(
                    delimiter) + 1)

    def test_an_ambiguous_sample_still_falls_back_to_the_sniffer(self):
        self.assertEqual(tables.sniff("one value\nanother\n").delimiter, ",")


def test_agent_count_and_sum_use_the_complete_verified_csv(tmp_path):
    root = tmp_path / "documents"
    root.mkdir()
    original = root / "register.csv"
    original.write_text("State,Injuries,Note\nAlaska,1,first\nTexas,2,\"first\nreport\"\nTexas,,pending\nTexas,4,last\n")
    db_path = tmp_path / "documents.sqlite"
    with closing(sqlite3.connect(db_path)) as db, patch.object(tables, "MAX_ROWS", 2):
        db.row_factory = sqlite3.Row
        publish_native(db, root, {"root": str(root)})
        table, = tables.catalog(db)
    assert table["truncated"] and table["row_count"] == 2
    calls = []

    def provider(prompt, body, name, schema, **kwargs):
        calls.append(name)
        question = json.loads(body)["question"]
        if name == "swift_route":
            route = {"route": "data", "answer": "", "document_query": question, "web_clause": 0,
                     "task_goal": "", "task_publish": False, "task_edit": False}
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(route)}}]}, 0
        assert name == "table_query"
        assert json.loads(body)["tables"][0]["indexed_prefix"]
        assert "with_row_count" in schema["required"]
        return plan(table=table["id"], column="Injuries", with_row_count=True,
                    filters=[{"column": "State", "op": "eq", "value": "Texas"}])

    with patch.object(agent.openrouter, "request_completion", side_effect=provider), \
            patch.object(agent, "compose", side_effect=AssertionError("unexpected escalation")):
        result = agent.turn(db_path, "From register.csv, show the Texas record count and total injuries.", web=False)
        assert (result["route"], result["status"]) == ("data", "answered")
        assert result["calculation"]["matched_row_count"] == 3
        assert result["calculation"]["results"][0]["value"] == "6"
        assert result["calculation"]["results"][0]["nulls"] == 1
        assert result["calculation"]["rows"] == [3, 4, 5]
        assert result["sources"] == [{"path": str(original), "locator": "rows 3–5, column Injuries",
                                      "quote": "count(*) and sum(Injuries) where State is Texas over 3 of 4 rows"}]
        assert calls.count("table_query") == 1
        original.write_text(original.read_text() + "Texas,99,changed\n")
        refused = agent.turn(db_path, "From register.csv, show the Texas record count and total injuries.", web=False)
        assert refused["reason"] == "source_changed_reingest" and not refused["sources"]


class FullCsvScalarTests(unittest.TestCase):
    def test_scalar_over_a_truncated_csv_streams_past_the_row_cap(self):
        # Overnight 2026-12-04 review: whole-table scalars must not stop at MAX_ROWS matching rows.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "docs"
            root.mkdir()
            (root / "big.csv").write_text("id,v\n" + "".join(f"{n},2\n" for n in range(1, 61)))
            db_path = Path(tmp) / "i.sqlite"
            with closing(sqlite3.connect(db_path)) as db:
                ingest(db, root)
            with closing(sqlite3.connect(db_path)) as db, db:
                table_id = db.execute("SELECT id FROM data_tables").fetchone()[0]
                db.execute("UPDATE data_tables SET truncated=1 WHERE id=?", (table_id,))
            with patch.object(tables, "MAX_ROWS", 10), \
                    patch.object(tables.openrouter, "request_completion",
                                 return_value=plan(table=table_id, operation="sum", column="v")), \
                    closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as db:
                result = tables.answer(db, "What is the total v in the big table?")
            self.assertEqual(result["status"], "answered", result)
            self.assertIn("120", result["answer"])


def test_running_totals_use_the_dated_observation_and_preserve_other_aggregates(tmp_path):
    root = tmp_path / "documents"
    root.mkdir()
    path = root / "dispatch.csv"
    path.write_text("Date,Depot,RunningTotal,Total crates,New crates\n"
                    "2026-02-04,East,25,10,10\n"
                    "2026-02-03,East,12,2,2\n"
                    "2026-02-01,East,15,15,15\n"
                    "2026-02-03,West,22,22,22\n")
    east = {"column": "Depot", "op": "eq", "value": "East"}
    cutoff = {"column": "Date", "op": "le", "value": "2026-02-03"}
    day = cutoff | {"op": "eq"}

    with closing(sqlite3.connect(":memory:")) as db:
        ingest(db, root)
        table, = tables.catalog(db)

        def ask(question, op, column="RunningTotal", filters=(), **kwargs):
            reply = plan(table=table["id"], operation=op, column=column, filters=list(filters), **kwargs)
            with patch.object(tables.openrouter, "request_completion", return_value=reply):
                return tables.answer(db, question)

        for op in ("sum", "max", "list"):
            result = ask("What was East's running total as of 2026-02-03?", op, filters=[east, cutoff])
            assert result["calculation"]["results"][0]["value"] == "12"
            assert result["calculation"]["rows"] == [3]
            assert result["sources"][0]["locator"] == "rows 3, column RunningTotal"
            assert "on 2026-02-03" in result["answer"]

        exact = day | {"value": "2026-02-05"}  # The planner used eq for an inclusive deadline between observations.
        result = ask("What was East's running total as of 2026-02-05?", "list", filters=[east, exact])
        assert result["calculation"]["results"][0]["value"] == "25"
        result = ask("How many new crates had East recorded by 2026-02-05?", "sum", "New crates", [east, exact])
        assert result["calculation"]["results"][0]["value"] == "27"

        ambiguous = ask("What was the running total as of 2026-02-03?", "sum", filters=[cutoff])
        assert ambiguous["reason"] == "ambiguous_cumulative" and not ambiguous["sources"]
        ambiguous = ask("Sum the running totals in dispatch.csv", "sum")
        assert ambiguous["reason"] == "ambiguous_cumulative" and not ambiguous["sources"]
        ambiguous = ask("Sum the running totals in dispatch.csv in February", "sum",
                        filters=[day | {"value": "2026-02"}])
        assert ambiguous["reason"] == "ambiguous_cumulative"

        for question, op, column, filters, expected in (
            ("Sum the running total across depots in dispatch.csv on 2026-02-03", "sum", "RunningTotal", [day], "34"),
            ("What was the highest East running total through 2026-02-03?", "max", "RunningTotal", [east, cutoff], "15"),
            ("What were total crates for East?", "sum", "Total crates", [east], "27"),
            ("How many new crates had East recorded by 2026-02-03?", "sum", "New crates", [east, cutoff], "17"),
        ):
            result = ask(question, op, column, filters)
            assert result["calculation"]["results"][0]["value"] == expected
