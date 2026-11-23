import json
import unittest
from unittest.mock import patch

from me4_voice import research


URL = "https://example.org/release?version=3.14&lang=en#details"


def completion(quotes, abstain=False):
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
        "abstain": abstain, "quotes": quotes,
    })}}]}


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.evidence = research.retain_sources([
            {"url": URL, "raw_content": "Release date: \n October 7, 2025."},
            {"url": URL, "raw_content": "Duplicate"},
            {"url": "javascript:alert(1)", "raw_content": "Irrelevant"},
            {"url": "https://example.org/missing", "content": "Only a generated snippet"},
        ])

    def test_verified_quote_preserves_exact_source_url(self):
        self.assertEqual(len(self.evidence), 1)
        quote = {"id": "W1", "quote": "Release date: October 7, 2025."}
        result = research.verify(completion([quote]), self.evidence)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["sources"], [{**quote, "url": URL}])

    def test_unknown_id_or_modified_quote_abstains_without_partial_citations(self):
        for quote, reason in [({"id": "W2", "quote": "October 7, 2025"}, "unknown_evidence_id"),
                              ({"id": "W1", "quote": "October 7, 2026"}, "unsupported_quote")]:
            with self.subTest(reason=reason):
                result = research.verify(completion([{"id": "W1", "quote": "Release date"}, quote]), self.evidence)
                self.assertEqual((result["reason"], result["sources"]), (reason, []))

    def test_no_raw_source_skips_model(self):
        with (patch.object(research, "search", return_value=({"results": []}, 10)),
              patch.object(research, "complete") as model):
            self.assertEqual(research.research("Unknown fact?")["reason"], "no_source_text")
        model.assert_not_called()

    def test_model_can_abstain_with_retrieved_sources(self):
        result = research.verify(completion([], abstain=True), self.evidence)
        self.assertEqual((result["reason"], result["sources"]), ("insufficient_evidence", []))
