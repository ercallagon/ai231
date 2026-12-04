"""Structured calculations: sourced operands, executed steps and the unchanged sentence checks (synthetic evidence)."""
import json
import os
import unittest
from unittest.mock import patch

from me4_voice import cited, grounded, openrouter, semantic, structured_calc

QUESTION = "By what percentage did service revenue grow from 2024 to 2025?"
EVIDENCE = [{"id": "E1", "document": "/d/annual.pdf", "label": "annual.pdf",
             "text": "Service revenue was 2,500 thousand euros in 2024 and 2,900 thousand euros in 2025."},
            {"id": "E2", "document": "/d/plan.md", "label": "plan.md",
             "text": "The 2026 plan assumes a renewal rate of 62% and 3,500 thousand euros."}]


def good():
    return {"abstain": False,
            "operands": [{"id": "a1", "value": "2500", "unit": "thousand euros", "unit_id": "1.1"},
                         {"id": "a2", "value": "2900", "unit": "thousand euros", "unit_id": "1.1"}],
            "steps": [{"id": "r1", "op": "percent_change", "args": ["a1", "a2"], "result": "16"}],
            "sentences": [{"text": "Service revenue changed by {r1}% from 2,500 to 2,900 thousand euros.",
                           "units": ["1.1"]}]}


class Structured(unittest.TestCase):
    def run_reply(self, reply, accepted=None, question=QUESTION):
        completion = ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(reply)}}]}, 1.0)
        with patch.object(openrouter, "request_text", return_value=completion) as model, \
                patch.object(semantic, "scope", side_effect=lambda q, claims, *a: set(range(len(claims)))
                             if accepted is None else accepted):
            result = cited.calculated_answer(question, grounded.Evidence(EVIDENCE))
        self.assertEqual(model.call_count, 1)
        return result

    def refused(self, change, reason="unsupported_calculation", **options):
        reply = good()
        change(reply)
        result = self.run_reply(reply, **options)
        self.assertEqual((result["status"], result["sources"]), ("abstained", []))
        if reason:
            self.assertEqual(result["reason"], reason)

    def test_correct_calculation_is_released_with_its_operand_citations(self):
        result = self.run_reply(good())
        self.assertEqual(result["answer"], "Service revenue changed by 16% from 2,500 to 2,900 thousand euros.")
        self.assertEqual([s["unit"] for s in result["sources"]], ["1.1"])

    def test_wrong_results_operands_units_and_citations_are_refused(self):
        self.refused(lambda r: r["steps"][0].update(result="18"), "unsupported_answer")
        self.refused(lambda r: r["steps"][0].update(result="20"), "unsupported_answer")
        self.refused(lambda r: r["operands"][1].update(value="3100"))
        self.refused(lambda r: r["operands"][1].update(value="3500"))  # stated, but not in the cited unit
        self.refused(lambda r: r["operands"][1].update(unit_id="9.9"))
        self.refused(lambda r: r["operands"][1].update(unit="euros"), "unsupported_answer")
        self.refused(lambda r: r["operands"][1].update(unit="%"))
        self.refused(lambda r: r["steps"][0].update(op="__import__"), None)

    def test_an_unused_wrong_step_is_ignored_and_a_percentage_product_means_percent_of(self):
        reply = good()
        reply["steps"].append({"id": "r2", "op": "sum", "args": ["a1", "a2"], "result": "9"})
        self.assertEqual(self.run_reply(reply)["status"], "answered")
        table, _ = cited.units(grounded.Evidence(EVIDENCE))
        reply["operands"].append({"id": "a3", "value": "62", "unit": "%", "unit_id": "2.1"})
        reply["steps"] = [{"id": "r3", "op": "product", "args": ["a1", "a3"], "result": "1550"}]
        self.assertEqual(structured_calc.execute(reply, table, QUESTION)["r3"][0], "1550")

    def test_a_part_and_whole_from_different_units_are_refused_and_a_size_is_not_signed_twice(self):
        self.refused(lambda r: (r["operands"][1].update(value="62", unit="", unit_id="2.1"),
                                r["steps"][0].update(op="percent", args=["a2", "a1"], result="2.48")), "unsupported_answer")
        known = {"r1": ("-7", -7, "", [], "x")}
        self.assertEqual(structured_calc.substitute("A shortfall of {r1} ML.", known), "A shortfall of 7 ML.")
        self.assertEqual(structured_calc.substitute("A change of {r1} ML.", known), "A change of -7 ML.")

    def test_unsupported_figures_causes_trends_and_scope_are_refused(self):
        def say(text):
            return lambda r: r["sentences"][0].update(text=text)
        self.refused(say("Service revenue changed by 17% from 2,500 to 2,900 thousand euros."), "unsupported_answer")
        self.refused(say("Service revenue changed by {r1}% because of new contracts."), "unsupported_answer")
        self.refused(say("Service revenue fell by {r1}%."), "unsupported_answer")
        self.refused(say("Service revenue changed by {r9}%."), "unsupported_answer")
        self.refused(say("Service revenue changed by {-r1}%."), "unsupported_answer")
        self.refused(lambda r: None, "unsupported_answer", accepted=set())

    def test_nothing_the_model_writes_is_evaluated(self):
        with self.assertRaises((ValueError, ArithmeticError)):
            structured_calc.decimal("__import__('os').system('true')")

    def test_gate(self):
        with patch.dict(os.environ, {"ME4_EVIDENCE_REASONING": "1"}):
            self.assertTrue(structured_calc.enabled("What is the combined on-time delivery rate?"))
            self.assertFalse(structured_calc.enabled("Explain how the pump is isolated."))
        with patch.dict(os.environ, {"ME4_EVIDENCE_REASONING": "0"}):
            self.assertFalse(structured_calc.enabled(QUESTION))


if __name__ == "__main__":
    unittest.main()
