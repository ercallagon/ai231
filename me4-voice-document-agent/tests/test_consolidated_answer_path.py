import os
import unittest
from unittest.mock import patch

from me4_voice import cited, evidence_select, openrouter


TABLE = {f"3.{n}": ("p", f"row {n}", f"row {n}", "doc") for n in range(1, 13)} | {"4.1": ("q", "x", "x", "doc")}


class RangeCitations(unittest.TestCase):
    def test_supplied_range_expands_to_listed_units(self):
        [(_, ids, _)] = cited.sentences("Values rose. [3.2-3.4]".replace("Values rose. ", "Values rose "), TABLE)
        self.assertEqual(ids, ["3.2", "3.3", "3.4"])

    def test_en_dash_and_mixed_list(self):
        [(_, ids, _)] = cited.sentences("A claim [4.1, 3.5–3.6].", TABLE)
        self.assertEqual(ids, ["4.1", "3.5", "3.6"])

    def test_unsafe_ranges_stay_unknown(self):
        for ref in ("3.1-3.12", "3.4-4.1", "3.11-3.14", "3.5-3.2"):
            [(_, ids, _)] = cited.sentences(f"A claim [{ref}].", TABLE)
            self.assertEqual(ids, [ref.replace(" ", "")], ref)
            self.assertEqual(cited.verify("A claim.", ids, "", TABLE, "q")[1], "unknown_unit")

    def test_without_table_nothing_expands(self):
        [(_, ids, _)] = cited.sentences("A claim [3.2-3.3].")
        self.assertEqual(ids, ["3.2-3.3"])


class AnswerRoute(unittest.TestCase):
    def test_default_is_pinned_glm_without_fallback(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ME4_ANSWER_MODEL", None)
            body = openrouter.for_answer(openrouter.completion_body("p", [], "text", {}, 100))
        self.assertEqual(body["model"], "z-ai/glm-5.3-flash")
        self.assertEqual(body["provider"]["only"], ["wafer/us"])
        self.assertFalse(body["provider"]["allow_fallbacks"])

    def test_gemini_rollback_and_invalid_setting(self):
        with patch.dict(os.environ, {"ME4_ANSWER_MODEL": "gemini"}):
            body = openrouter.for_answer(openrouter.completion_body("p", [], "text", {}, 100))
        self.assertEqual((body["model"], body["provider"]), (openrouter.MODEL, openrouter.provider()))
        with patch.dict(os.environ, {"ME4_ANSWER_MODEL": "other"}), self.assertRaises(ValueError):
            openrouter.answer_model()

    def test_other_calls_keep_gemini(self):
        body = openrouter.completion_body("p", [], "text", {}, 100)
        self.assertEqual(body["model"], openrouter.MODEL)


class Selection(unittest.TestCase):
    def test_trigger(self):
        self.assertTrue(evidence_select.triggered("Compare the two programs"))
        self.assertTrue(evidence_select.triggered("List down the approved incentives"))
        self.assertFalse(evidence_select.triggered("What was net income in 2024?"))


if __name__ == "__main__":
    unittest.main()
