"""Frozen synthetic turns with real FTS5 and verifiers and fake provider responses."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from me4_voice import agent
from me4_voice.index import ingest


WAIT = "The Lumen beacon must wait 41 seconds before restart."
PUBLIC = "The city's public benchmark for beacon restart is 50 seconds."
URL = "https://example.test/beacons?edition=2"
DOCUMENT_QUESTION = "According to the Lumen handbook, what is the beacon restart delay?"
PUBLIC_QUESTION = "What is the city's public benchmark for beacon restart?"
COMBINED_QUESTION = f"Compare the Lumen handbook delay with this: {PUBLIC_QUESTION}"
MISSING_QUESTION = "What is the Lumen beacon serial number in the handbook?"
FOLLOWUP = "How long does it wait again?"


def completion(value):
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}],
            "usage": {"cost": 0}}


def route(name, doc="", web=0, answer=""):
    return completion({"route": name, "document_query": doc, "web_clause": web, "answer": answer})


class AgentTurnTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        docs = root / "docs"
        docs.mkdir()
        self.original = docs / "Lumen handbook.md"
        self.original.write_text(f"# Restart\n\n{WAIT}\n", encoding="utf-8")
        self.db = root / "documents.sqlite"
        with closing(sqlite3.connect(self.db)) as db:
            ingest(db, docs)
        self.search = self.enterContext(patch.object(agent.research, "search", return_value=(
            {"results": [{"url": URL, "raw_content": PUBLIC}], "usage": {"credits": 1}}, 4.0,
        )))

    def test_frozen_routing_and_grounding(self):
        cases = [
            ("Hello there", "", route("direct", answer="Hello!"), "direct", "answered", "Hello!", [], (1, 0)),
            ("Calculate 19 * 4", "", None, "utility", "answered", "76", [], (0, 0)),
            (DOCUMENT_QUESTION, "", route("documents", doc=DOCUMENT_QUESTION), "documents", "answered", WAIT,
             ["document"], (2, 0)),
            (PUBLIC_QUESTION, "", route("web", web=1), "web", "answered", PUBLIC,
             ["web"], (2, 1)),
            (COMBINED_QUESTION, "", route("combined", doc=DOCUMENT_QUESTION, web=3),
             "combined", "answered", f"{WAIT}\n{PUBLIC}", ["document", "web"], (2, 1)),
            (MISSING_QUESTION, "", route("documents", doc=MISSING_QUESTION), "documents", "abstained", None,
             [], (2, 0)),
            (FOLLOWUP, DOCUMENT_QUESTION, route("documents", doc=DOCUMENT_QUESTION), "documents",
             "answered", WAIT, ["document"], (2, 0)),
            (FOLLOWUP, "", route("clarify", answer="Which beacon do you mean?"), "clarify", "abstained",
             "Which beacon do you mean?", [], (1, 0)),
        ]
        for question, prior, choice, expected_route, status, answer, citation_types, calls in cases:
            with self.subTest(question=question, prior=prior):
                self.search.reset_mock()
                def provider(_, content, schema, __):
                    payload = json.loads(content)
                    if schema == "swift_route":
                        self.assertEqual(payload["question"], question)
                        self.assertEqual(payload["previous_user_question"], prior)
                        self.assertEqual(payload["web_clauses"]["1"], question)
                        return choice, 5.0
                    self.assertEqual(schema, "grounded_quotes")
                    evidence = payload["evidence"]
                    if status == "abstained":
                        return completion({"abstain": True, "quotes": []}), 6.0
                    quotes = [{"id": row["id"], "quote": PUBLIC if row["id"].startswith("W") else WAIT}
                              for row in evidence]
                    return completion({"abstain": False, "quotes": quotes}), 6.0

                with patch.object(agent.openrouter, "request_completion", side_effect=provider) as model:
                    result = agent.turn(self.db, question, previous_question=prior)
                self.assertEqual((model.call_count, self.search.call_count), calls)
                if self.search.called:
                    self.search.assert_called_once_with(PUBLIC_QUESTION, ())
                self.assertEqual((result["route"], result["status"]), (expected_route, status))
                if answer is not None:
                    self.assertEqual(result["answer"], answer)
                kinds = []
                for source in result["sources"]:
                    if "url" in source:
                        kinds.append("web")
                        self.assertEqual(source["url"], URL)
                        self.assertEqual(source["quote"], PUBLIC)
                    else:
                        kinds.append("document")
                        self.assertEqual(Path(source["path"]), self.original)
                        self.assertEqual(source["locator"], "Restart (lines 3–3)")
                        self.assertEqual(source["quote"], self.original.read_text().splitlines()[2])
                self.assertEqual(kinds, citation_types)

    def test_combined_rejects_full_question_unknown_and_model_authored_clauses(self):
        for web in (1, 99, "secret serial number from a previous turn"):
            with self.subTest(web=web), patch.object(
                agent.openrouter, "request_completion", return_value=(
                    route("combined", doc=DOCUMENT_QUESTION, web=web), 1.0)
            ):
                result = agent.turn(self.db, COMBINED_QUESTION)
                self.assertEqual((result["route"], result["status"]), ("clarify", "abstained"))
        self.search.assert_not_called()

    def test_public_clause_is_dispatched_in_its_original_form(self):
        original = "when was Python 3.14.0 released?"
        question = f"In our Lumen handbook, how long must the beacon wait? Also, {original}"
        with patch.object(agent.openrouter, "request_completion", side_effect=[
            (route("combined", doc=DOCUMENT_QUESTION, web=3), 1.0),
            (completion({"abstain": True, "quotes": []}), 1.0),
        ]):
            agent.turn(self.db, question)
        self.search.assert_called_once_with(original, ())

    def test_combined_needs_both_valid_sources(self):
        with closing(sqlite3.connect(self.db)) as db:
            doc_id = db.execute("SELECT id FROM evidence").fetchone()[0]
        doc = {"id": doc_id, "quote": WAIT}
        for quotes, reason in (
            ([doc], "missing_requested_source_type"),
            ([doc, {"id": "W1", "quote": "A fabricated public benchmark."}], "unsupported_quote"),
            ([doc, {"id": "W42", "quote": PUBLIC}], "unknown_evidence_id"),
        ):
            with self.subTest(reason=reason), patch.object(agent.openrouter, "request_completion", side_effect=[
                (route("combined", doc=DOCUMENT_QUESTION, web=3), 1.0),
                (completion({"abstain": False, "quotes": quotes}), 1.0),
            ]):
                result = agent.turn(self.db, COMBINED_QUESTION)
                self.assertEqual((result["status"], result["reason"], result["sources"]),
                                 ("abstained", reason, []))

    def test_combined_stops_before_search_when_local_evidence_is_unavailable(self):
        self.original.write_text("The document has changed.", encoding="utf-8")
        with patch.object(agent.openrouter, "request_completion", return_value=(
            route("combined", doc=DOCUMENT_QUESTION, web=3), 1.0)
        ) as model:
            result = agent.turn(self.db, COMBINED_QUESTION)
        self.assertEqual(result["reason"], "source_changed_reingest")
        self.search.assert_not_called()
        model.assert_called_once()
