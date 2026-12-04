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
