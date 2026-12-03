"""Grounded unit scaling in cited verification (hr-243, 2026-12-03), offline: model calls are doubles."""

import unittest
from unittest.mock import patch

from me4_voice import cited, grounded, openrouter, semantic

QUESTION = "Is Germany's net inflow of third-country nationals greater than 700,000?"


def evidence(inflow_caption="Table 18: Composition of inflows of movers (in 1 000s and %), 2021-2022",
             outflow_caption="Table 19: Composition of outflows of movers (in 1 000s and %), 2021-2022"):
    return grounded.Evidence([
        {"id": "hr__p134", "label": "page hr__p134", "text": (
            f"{inflow_caption}\n| | 1 000s | | % |\n| | 2021 | 2022 | 2022 |\n| DE | 313 | 1031 | 75 |")},
        {"id": "hr__p137", "label": "page hr__p137", "text": (
            f"{outflow_caption}\n| | 1 000s | | % |\n| | 2021 | 2022 | 2022 |\n| DE | 106 | 97 | 22 |")}])


def run(draft, ev=None):
    reply = {"choices": [{"finish_reason": "stop", "message": {"content": draft}}], "usage": {"cost": 0.001}}
    with patch.object(openrouter, "request_text", return_value=(reply, 1.0)), \
         patch.object(semantic, "scope", lambda q, claims, usage, context="": set(range(len(claims)))), \
         patch.object(semantic, "recover", lambda *a: []):
        return cited.answer(QUESTION, ev or evidence())


SCALED = ("In 2022, Germany's net inflow of third-country nationals was about 934,000 (inflow 1,031,000 minus "
          "outflow 97,000), which exceeds 700,000 [1.4, 2.4 | 1031 - 97].")


class GroundedScaleTest(unittest.TestCase):
    def test_declared_thousands_restated_consistently_is_released(self):
        result = run(SCALED)
        self.assertEqual(result["status"], "answered")
        self.assertIn("934,000", result["answer"])

    def test_unscaled_statement_is_unchanged(self):
        result = run("Germany's net inflow was 934 thousand (1031 minus 97) [1.4, 2.4 | 1031 - 97].")
        self.assertEqual(result["status"], "answered")

    def test_no_declared_unit_refuses_scaling(self):
        ev = evidence("Table 18: Composition of inflows of movers, 2021-2022",
                      "Table 19: Composition of outflows of movers, 2021-2022")
        ev = grounded.Evidence([{**p, "text": p["text"].replace("1 000s", "count")} for p in ev.passages.values()])
        self.assertEqual(run(SCALED, ev)["status"], "abstained")

    def test_mixed_units_refuse_scaling(self):
        ev = evidence(outflow_caption="Table 19: Composition of outflows of movers (in millions), 2021-2022")
        ev = grounded.Evidence([{**p, "text": p["text"].replace("| | 1 000s | | % |", "| | | | % |")
                                 if p["id"] == "hr__p137" else p["text"]} for p in ev.passages.values()])
        self.assertEqual(run(SCALED, ev)["status"], "abstained")

    def test_wrong_scaled_result_is_refused(self):
        self.assertEqual(run(SCALED.replace("934,000", "944,000"))["status"], "abstained")

    def test_operand_left_unscaled_is_refused(self):
        self.assertEqual(run(SCALED.replace("outflow 97,000", "outflow 97"))["status"], "abstained")

    def test_arbitrary_millions_are_refused(self):
        draft = SCALED.replace("934,000", "934,000,000").replace("1,031,000", "1,031,000,000").replace(
            "97,000", "97,000,000")
        self.assertEqual(run(draft)["status"], "abstained")

    def test_percentage_column_is_never_scaled(self):
        self.assertEqual(run("The shares differ by 53,000 (75,000 minus 22,000) [1.4, 2.4 | 75 - 22].")["status"],
                         "abstained")


def row_evidence(outflow_unit="1 000s"):
    return grounded.Evidence([{"id": "hr__p134", "label": "page hr__p134", "text": (
        "| Table 18: Composition of inflows (in 1 000s and %). 2021-2022 | DE | Third-country nationals | "
        "2021: 313 (1 000s), 47%; 2022: 1031 (1 000s), 75% |\n"
        f"| Table 19: Composition of outflows. 2021-2022 | DE | Third-country nationals | "
        f"2021: 106 ({outflow_unit}), 24%; 2022: 97 ({outflow_unit}), 22% |")}])


ROW_DRAFT = ("Yes, in 2022 Germany's net inflow was 934,000 (inflows of 1,031,000 minus outflows of 97,000), "
             "greater than 700,000 [1.1, 1.2 | 1031 - 97].")


class StructuralRowScaleTest(unittest.TestCase):
    def test_per_value_units_in_verified_rows_ground_the_multiplier(self):
        self.assertEqual(run(ROW_DRAFT, row_evidence())["status"], "answered")

    def test_per_value_units_must_agree(self):
        self.assertEqual(run(ROW_DRAFT, row_evidence("millions"))["status"], "abstained")

    def test_result_without_scaled_operands_is_refused(self):
        draft = "The net inflow was 934,000 [1.1, 1.2 | 1031 - 97]."
        self.assertEqual(run(draft, row_evidence())["status"], "abstained")


if __name__ == "__main__":
    unittest.main()
