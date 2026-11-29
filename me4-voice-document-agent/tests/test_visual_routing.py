"""Focused G18 regressions for routing chart questions through original-pixel verification."""

from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from me4_voice import agent


class VisualRoutingTest(unittest.TestCase):
    def run_turn(self, question, answer):
        with TemporaryDirectory() as temp, \
             patch.object(agent, "document_probe", return_value=[{"file": "energy.pdf"}]), \
             patch.object(agent, "ask_sync", return_value=answer) as ask, \
             patch.object(agent, "openrouter") as router:
            result = agent.turn(temp + "/index.sqlite", question, web=False)
        return result, ask, router

    def test_lumenford_chart_route_uses_verified_visual_document_path(self):
        question = "How much did the Lumenford energy chart increase from 2020 to 2025?"
        verified = {"status": "answered", "answer": "14 MWh in 2020 to 32 MWh in 2025; peak 41 MWh in 2022.",
                    "sources": [{"id": "energy__p1", "path": "energy.pdf", "locator": "page 1",
                                 "evidence_kind": "pixels"}]}

        result, ask, router = self.run_turn(question, verified)

        self.assertEqual(result["route"], "documents")
        self.assertEqual(result["answer"], verified["answer"])
        self.assertEqual(result["sources"], verified["sources"])
        ask.assert_called_once_with(unittest.mock.ANY, question, None)
        router.assert_not_called()

    def test_chart_question_abstains_when_only_ocr_runs_cannot_pair_values(self):
        question = "Which year is highest on the indexed chart?"
        ocr_only = {"status": "answered", "answer": "2025 at 41 MWh.",
                    "sources": [{"id": "energy__p1", "path": "energy.pdf", "locator": "page 1",
                                 "quote": "2020 2021 2022 2023 2024 2025 14 25 41 33 36 32",
                                 "evidence_kind": "text"}]}

        result, ask, router = self.run_turn(question, ocr_only)

        self.assertEqual(result["route"], "documents")
        self.assertEqual(result["status"], "abstained")
        self.assertEqual(result["reason"], "visual_evidence_required")
        self.assertEqual(result["sources"], [])
        self.assertNotIn("41", result["answer"])
        ask.assert_called_once()
        router.assert_not_called()


if __name__ == "__main__":
    unittest.main()
