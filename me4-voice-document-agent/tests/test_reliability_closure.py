import json
import sqlite3
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

from me4_voice import agent, analysis, index, jobs, openrouter, report, tables, voice_server
from test_analysis import database, plan


def test_missing_calculated_operands_do_not_produce_a_partial_total():
    db = database({"stock.csv": ["Product Name,Amount,Cost", "Tea,3,12", "Soap,2,", "Soda,4,5"]})
    catalog = tables.catalog(db)
    proposed = plan(table=catalog[0]["id"], join={"table": ""}, group_by=[], sort=[],
                    measures=[{"op": "sum", "column": "Value", "name": "Inventory value"}],
                    derived=[{"name": "Value", "op": "multiply", "left": "Amount", "right": "Cost"}])
    with pytest.raises(analysis.Refused, match="lacks an operand"):
        analysis.run(db, catalog, proposed)
    proposed["filters"] = [{"column": "Product Name", "value": "Tea", "op": "eq"}]
    assert analysis.run(db, catalog, proposed)["rows"] == [["36"]]
    with pytest.raises(analysis.Refused, match="requested multiplier"):
        analysis.check_computation(proposed, catalog, "Calculate inventory value by multiplying Amount by Discount.")
    proposed["derived"][0]["right"] = "400"
    with pytest.raises(analysis.Refused, match="literal supplied"):
        analysis.check_computation(proposed, catalog, "Calculate inventory value by multiplying Amount and Cost.")


def test_multi_measure_and_fixed_date_intents_cannot_drop_requested_fields():
    db = database({"storage.csv": ["Item,Shelf Qty,Unit Price,Expiry Date", "A,3,8,2027-01-09", "B,5,12,2027-01-12"]})
    catalog = tables.catalog(db)
    stock = plan(table=catalog[0]["id"], join={"table": ""}, group_by=[], sort=[], derived=[], columns=[],
                 measures=[{"op": "sum", "column": "Shelf Qty", "name": "Shelf total"},
                           {"op": "average", "column": "Unit Price", "name": "Mean price"}])
    q = "Give total shelf quantity and mean unit price."
    analysis.check_computation(stock, catalog, q)
    assert analysis.run(db, catalog, stock)["rows"] == [["8", "10"]]
    with pytest.raises(analysis.Refused, match="every requested measure"):
        analysis.check_computation(stock | {"measures": stock["measures"][:1]}, catalog, q)
    wrong = stock | {"measures": [stock["measures"][0] | {"column": "Unit Price"}, stock["measures"][1]]}
    with pytest.raises(analysis.Refused, match="explicitly requested column"):
        analysis.check_computation(wrong, catalog, q)
    date_plan = stock | {"columns": ["Days left"], "measures": [], "derived": [
        {"name": "Days left", "left": "Expiry Date", "right": "2027-01-01", "op": "days_until"}]}
    date_prompt = "As of 1 January 2027, how many days until the items expire?"
    analysis.check_computation(date_plan, catalog, date_prompt)
    assert analysis.run(db, catalog, date_plan)["rows"] == [["8"], ["11"]]
    date_plan["derived"][0]["right"] = "today"
    with pytest.raises(analysis.Refused):
        analysis.check_computation(date_plan, catalog, date_prompt)


def test_explicit_arithmetic_reports_provider_failure_without_fallback(tmp_path):
    (tmp_path / "Depot.csv").write_text("SKU,Quantity,Cost\nA,2,3\n")
    db = tmp_path / "index.sqlite"
    with sqlite3.connect(db) as con:
        index.ingest(con, tmp_path)
    q = "Compute the Depot inventory value by multiplying Quantity by Cost."
    with patch.object(openrouter, "request_completion", side_effect=RuntimeError("unavailable")) as provider:
        answer = agent.turn(db, q, web=False)
    assert provider.call_count == 1
    assert answer["status"] == "abstained" and answer["reason"] == "model_unavailable"


class LocalReportTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_local_submission_downloads_exact_checked_content(self):
        with TemporaryDirectory() as home:
            folder = Path(home)
            (folder / "North Depot.csv").write_text("Product Name,Unit Price\nCedar Tea,8\nOak Soap,3\n")
            (folder / "South Depot.csv").write_text("Product Name,Unit Price\nCedar Tea,6\n")
            db, queue = folder / "index.sqlite", str(folder / "jobs.sqlite")
            with sqlite3.connect(db) as con:
                index.ingest(con, folder)
            token = "local-test-token"
            headers = {"Authorization": "Bearer " + token}
            prompt = ("Write a local Markdown report using both inventory workbooks. "
                      "Show their row counts and their difference, compare unit prices for Cedar Tea, "
                      "and cite both workbooks. Keep it private and local.")
            assert report.comparison_sections(prompt)
            assert not report.comparison_sections(prompt + " Calculate the margin for each workbook.")
            with patch.object(openrouter, "request_completion", side_effect=AssertionError("model call")):
                async with TestClient(TestServer(voice_server.build_app(db, token=token, jobs_db=queue))) as client:
                    reply = await (await client.post("/api/turn", headers=headers, json={"question": prompt})).json()
                    task = reply["task"]
                    self.assertEqual((task["kind"], task["status"]), ("local_report", "queued"))
                    href = f"/api/jobs/{task['id']}/files/report.md"
                    self.assertEqual((await client.get(href, headers=headers)).status, 404)
                    jobs.Worker(queue).serve(once=True)
                    checked = jobs.get(queue, task["id"])
                    self.assertEqual(checked["status"], "completed")
                    self.assertEqual((await client.get(href)).status, 401)
                    result = await client.get(href, headers=headers)
                    self.assertEqual(result.status, 200)
                    file = await result.read()
                    self.assertIn(b"2 data rows", file)
                    self.assertIn(b"1 data rows", file)
                    self.assertIn(b"by 2.", file)
                    self.assertEqual(sha256(file).hexdigest(), checked["result"]["manifest"][0]["sha256"])
                    missing = prompt.replace("Cedar Tea", "Unlisted product")
                    response = await client.post("/api/turn", headers=headers, json={"question": missing})
                    id_ = (await response.json())["task"]["id"]
                    jobs.Worker(queue).serve(once=True)
                    self.assertEqual(jobs.get(queue, id_)["status"], "failed")
                    self.assertEqual((await client.get(f"/api/jobs/{id_}/files/report.md", headers=headers)).status, 404)
                    self.assertEqual({job["kind"] for job in jobs.overview(queue)}, {"local_report"})


def test_ambiguous_performance_calls_for_clarification():
    result = agent.turn(Path("unused.sqlite"), "Which branch has better inventory performance?", web=False)
    assert result["route"] == "clarify" and result["reason"] == "metric_unclear"


def test_directory_count_and_lookup_preserves_a_literal_row(tmp_path):
    from xml.sax.saxutils import escape
    from zipfile import ZipFile

    original = tmp_path / "directory.docx"
    rows = [("Site Name", "Site Code", "Site Manager")]
    rows += [(f"Building {i:02}", f"ZR-{i:04}", f"Manager {i:02}") for i in range(31)]
    xml = "".join("<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p></w:tc>"
                                     for text in row) + "</w:tr>" for row in rows)
    with ZipFile(original, "w") as doc:
        doc.writestr("word/document.xml",
                     '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                     f"<w:body><w:tbl>{xml}</w:tbl></w:body></w:document>")
    db = tmp_path / "index.sqlite"
    with sqlite3.connect(db) as con:
        index.ingest(con, tmp_path)
    with patch.object(openrouter, "request_completion", side_effect=AssertionError("model call")):
        result = agent.turn(db, "How many named site rows are in the directory, and who manages Building 29? Include its site code.", web=False)
    assert result["status"] == "answered"
    assert "31 named rows" in result["answer"] and "ZR-0029" in result["answer"] and "Manager 29" in result["answer"]
    assert "Building 29 | ZR-0029 | Manager 29" in result["sources"][0]["quote"]
