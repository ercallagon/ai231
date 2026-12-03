from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from me4_voice import grounded, web_recovery
from me4_voice.__main__ import VISUAL_QUESTION


def outcome(status, reason=None):
    return {"status": status, "reason": reason, "usage": [{"cost": 1}], "replies": ["draft"]}


class WebRecoveryTest(TestCase):
    def setUp(self):
        self.source = grounded.Evidence([{"id": "s1", "text": "The original supplied result."}])

    def test_successes_and_relative_time_abstentions_use_the_original_route(self):
        with patch.object(web_recovery.web_answer, "answer") as model, patch.object(web_recovery, "search") as search:
            for question, first in [
                ("Who directed the film?", outcome("answered")),
                ("Who directed the film?", outcome("invalid_premise")),
                ("What is its latest price?", outcome("abstained", "insufficient_evidence")),
                ("What's the share price right now?", outcome("abstained", "insufficient_evidence")),
                ("Which club members went to college together?", outcome("abstained", "unsupported_quote")),
                ("What was the aggregate total?", outcome("abstained", "insufficient_evidence")),
                ("When did the lead actor die?", outcome("abstained", "unsupported_figure")),
            ]:
                self.assertEqual((first, self.source),
                                 web_recovery.recover(question, [], self.source, first, "", None))
            model.assert_not_called()
            search.assert_not_called()

    def test_uses_original_evidence_for_a_failed_quote_and_preserves_usage(self):
        original = outcome("abstained", "unsupported_quote")
        with patch.object(web_recovery.web_answer, "answer", return_value=outcome("answered")) as model:
            result, evidence = web_recovery.recover("Who was elected?", [], self.source, original, "", None)
        model.assert_called_once_with("Who was elected?", self.source, "", None)
        self.assertIs(evidence, self.source)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(len(result["usage"]), 2)

    def test_selected_snapshot_preserves_labels_rows_and_original_path(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sports.html"
            path.write_text("<html><head><title>Athletics</title></head><body><h2>2021 League Results</h2>"
                            "<table><tr><th>Event</th><th>Winner</th></tr>"
                            "<tr><td>100 m final</td><td>Mira Okonkwo</td></tr></table></body></html>")
            pages = [{"path": str(path), "page_name": "2021 League Results"}]
            evidence = web_recovery.search("Who won the 100 m final in the 2021 League?", pages)
        self.assertTrue(evidence.passages)
        self.assertTrue(any("100 m final | Mira Okonkwo" in row["text"] and "Winner" in row["text"]
                            for row in evidence.passages.values()))
        self.assertTrue(all(row["document"] == "W0" and row["path"] == str(path)
                            for row in evidence.passages.values()))

    def test_scope_refusal_preserves_the_original_abstention(self):
        original = outcome("abstained", "unsupported_calculation")
        with patch.object(web_recovery.web_answer, "answer",
                          return_value=outcome("abstained", "unsupported_scope")):
            result, evidence = web_recovery.recover("How many titles did the club win?", [], self.source,
                                                   original, "", None)
        self.assertIs(evidence, self.source)
        self.assertEqual(result["reason"], "unsupported_calculation")
        self.assertEqual(len(result["usage"]), 2)


class VisualSemanticsTest(TestCase):
    def test_syntactic_brackets_do_not_route_as_shapes(self):
        self.assertIsNone(VISUAL_QUESTION.search("Explain square bracket notation for dictionaries."))
        self.assertIsNone(VISUAL_QUESTION.search("Show a safe way to use square-brackets in Python."))
        self.assertIsNotNone(VISUAL_QUESTION.search("How many squares overlap?"))
        self.assertIsNotNone(VISUAL_QUESTION.search("How many square brackets are shown in the diagram?"))
