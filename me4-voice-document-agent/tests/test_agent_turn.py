"""Frozen synthetic turns with real FTS5 and verifiers and fake provider responses."""

from contextlib import closing
import json
import time
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
import unittest.mock
from unittest.mock import patch

from me4_voice import agent
from me4_voice.index import ingest


WAIT = "The Lumen beacon must wait 41 seconds before restart."
PUBLIC = "The city's public benchmark for beacon restart is 50 seconds."
URL = "https://example.test/beacons?edition=2"
DOCUMENT_QUESTION = "According to the Lumen handbook, what is the beacon restart delay?"
# Worded so the documents fast path does not take it: these tests are about what the router decides.
ROUTED_QUESTION = "Tell me how long the Lumen beacon must wait before restart."
PUBLIC_QUESTION = "What is the city's public benchmark for beacon restart?"
COMBINED_QUESTION = f"Compare the Lumen handbook delay with this: {PUBLIC_QUESTION}"
MISSING_QUESTION = "What is the Lumen beacon serial number in the handbook?"
FOLLOWUP = "How long does it wait again?"


def completion(value):
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}],
            "usage": {"cost": 0}}


def synthesis(quotes, answer, *, abstain=False):
    return completion({"abstain": abstain, "invalid_premise": False, "quotes": quotes, "images": [],
                       "calculation": "", "answer": answer})


def route(name, doc="", web=0, answer=""):
    return completion({"route": name, "document_query": doc, "web_clause": web, "answer": answer})


def streamed(model, step=7, delay=0.0):
    """openrouter.stream_completion's double for a request_completion double: the same reply, delivered in chunks
    of `step` characters `delay` seconds apart (a timed stream when delay > 0)."""
    def stream(prompt, content, name, schema, on_content, max_tokens=1024, **_):
        result, ms = model(prompt, content, name, schema)
        text = result["choices"][0]["message"]["content"]
        for end in range(step, len(text) + step, step):
            if delay:
                time.sleep(delay)
            on_content(text[:end])
        return result, ms
    return stream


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
        self.web = self.enterContext(patch.object(agent, "web_available", return_value=True))

    def test_document_quote_request_keeps_named_source_and_original_question(self):
        question = "Which delay is listed in the Lumen handbook?"

        def provider(_, content, schema, __, **___):
            payload = json.loads(content)
            if schema == "swift_route":
                return route("documents", doc="Which delay is listed?"), 1
            self.assertEqual(payload["question"], question)
            row = next(row for row in payload["evidence"] if row["file"] == self.original.name)
            self.assertEqual(row["text"], WAIT)
            self.assertIn("Restart", row["locator"])
            return completion({"abstain": False, "quotes": [{"id": row["id"], "quote": WAIT}]}), 1

        with patch.object(agent, "fast_documents", return_value=None), \
                patch.object(agent.openrouter, "request_completion", side_effect=provider) as calls:
            result = agent.turn(self.db, question)
        self.assertEqual((result["route"], result["answer"], calls.call_count), ("documents", WAIT, 2))
        self.assertEqual(result["sources"][0]["path"], str(self.original))

    def test_historical_measure_uses_the_index_when_the_router_proposes_web(self):
        original = self.original.parent / "series.csv"
        columns = [f"other_{i}" for i in range(30)]
        original.write_text(
            f"Plant,FiscalYear,{','.join(columns)},solar_share_elec\n"
            f"Alder,2021,{','.join(['0'] * 30)},14\nAlder,2022,{','.join(['0'] * 30)},18\n"
        )
        with closing(sqlite3.connect(self.db)) as db:
            ingest(db, self.original.parent)
            table, = agent.tables.catalog(db)
        question = "Compare Alder's solar share of electricity in 2021 and 2022."
        seen = []

        def provider(_, content, name, __, **kwargs):
            payload = json.loads(content)
            seen.append(name)
            if name == "swift_route":
                offered, = payload["indexed_tables"]
                self.assertEqual(offered["matched_measures"], ["solar_share_elec"])
                self.assertIn("solar_share_elec", offered["columns"])
                return route("web", web=1), 1
            self.assertEqual(payload["question"], question)
            return completion({"table": table["id"], "abstain": False, "operation": "list", "column": "solar_share_elec",
                               "filters": [{"column": "FiscalYear", "op": "eq", "value": year}
                                           for year in ("2021", "2022")],
                               "group_by": "", "compare_column": "", "across": []}), 1

        with patch.object(agent.openrouter, "request_completion", side_effect=provider):
            result = agent.turn(self.db, question)
        self.assertEqual((result["route"], seen), ("data", ["swift_route", "table_query"]))
        self.assertEqual(result["sources"][0]["path"], str(original))
        self.assertEqual(result["calculation"]["results"][0]["value"], [(2, "14"), (3, "18")])
        self.search.assert_not_called()

        for followup, extra in (("And in 2020?", {}), ("What about Birch?", {}),
                                ("Search online for the 2021 figures.", {"external": True})):
            history = [{"user": question, "status": "answered", "route": "data"},
                       {"user": "And in 2019?", "status": "answered", "route": "data"}]
            with patch.object(agent.openrouter, "request_completion", return_value=(route("web", web=1), 1)), \
                    patch.object(agent, "public_research", return_value={"status": "answered", "answer": PUBLIC}) as web, \
                    patch.object(agent, "data_answer", return_value=result) as data:
                reply = agent.turn(self.db, followup, history=history)
            if extra:
                self.assertEqual(reply["route"], "web")
                web.assert_called_once_with(followup, None)
                data.assert_not_called()
            else:
                self.assertEqual(reply["route"], "data")
                self.assertEqual(data.call_args[0][1], f"Prior question: {question}\nAnd in 2019?\nCurrent question: {followup}")
                web.assert_not_called()

    def test_short_document_followup_prefers_the_unique_original_that_supplied_the_prior_quote(self):
        self.original.write_text(f"# Restart\n\n{WAIT}\nThe coordinator is Priya Moss.\n")
        other = self.original.parent / "Other beacon.md"
        other.write_text("# Restart\n\nThe coordinator is Evie Grant.\n")
        with closing(sqlite3.connect(self.db)) as db:
            ingest(db, self.original.parent)
        question = "And who is the coordinator?"
        previous = {"user": DOCUMENT_QUESTION, "swift": WAIT, "status": "answered", "route": "documents"}

        def respond(_, content, schema, __, **kwargs):
            if schema == "swift_route":
                return route("documents", doc="Compare coordinators of the two beacons"), 1
            payload = json.loads(content)
            self.assertEqual(payload["question"], question)
            rows = payload["evidence"]
            self.assertEqual({row["file"] for row in rows}, {self.original.name})
            return completion({"abstain": False, "quotes": [
                {"id": rows[0]["id"], "quote": "The coordinator is Priya Moss."}]}), 1

        with patch.object(agent.openrouter, "request_completion", side_effect=respond) as model:
            result = agent.turn(self.db, question, history=[previous])
        self.assertEqual((result["answer"], model.call_count), ("The coordinator is Priya Moss.", 2))
        self.assertEqual(result["sources"][0]["path"], str(self.original))
        self.assertEqual(result["followup_scope"], "prior_source")
        for query, turn in [
            ("And who is the coordinator in the other manual?", previous),
            (question, previous | {"swift": "It must wait before the next restart."}),
            ("And who filed the permit application?", previous),
        ]:
            with self.subTest(query=query, previous=turn):
                self.assertFalse(agent.anchored_followup(self.db, query, turn))
        other.write_text(f"# Restart\n\n{WAIT}\nThe coordinator is Evie Grant.\n")
        with closing(sqlite3.connect(self.db)) as db:
            ingest(db, self.original.parent)
        self.assertFalse(agent.anchored_followup(self.db, question, previous))

    def test_named_deck_scopes_quotes_without_losing_an_unnamed_comparison(self):
        from pptx import Presentation
        from me4_voice import progressive
        from me4_voice.__main__ import retrieve_evidence

        root = self.original.parent
        for region, seats in (("East", 19), ("West", 34)):
            deck = Presentation()
            deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = f"Aster {region} Operations"
            deck.slides.add_slide(deck.slide_layouts[5]).shapes.title.text = f"Maintenance seats | {seats}"
            deck.save(root / f"Aster_{region}_Operations.pptx")
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            progressive.publish_native(db, root, {"root": str(root)}, None)
            named = retrieve_evidence(db, "How many maintenance seats are in Aster's West Operations deck?",
                                      named_deck=True)[0]
            self.assertEqual({Path(row["path"]).name for row in named}, {"Aster_West_Operations.pptx"})
            self.assertTrue(any(row["locator"] == "slide 2" and "34" in row["text"] for row in named))
            unnamed = retrieve_evidence(db, "How many maintenance seats are in Aster's operations decks?",
                                        named_deck=True)[0]
            self.assertEqual({Path(row["path"]).stem for row in unnamed if row["locator"] == "slide 2"},
                             {"Aster_East_Operations", "Aster_West_Operations"})

    def test_a_long_creative_direct_answer_is_kept_and_a_long_clarify_is_not(self):
        # Pi 2026-11-29 (batch 1, C03): a story over 600 characters was rejected and the clarify text spoken.
        fields = {key: "" for key in agent.ROUTE_FIELDS} | {"web_clause": 0, "task_publish": False, "task_edit": False}
        story = "The keeper climbed the stairs at dusk and lit the lamp. " * 30  # about 1,700 characters
        decided = agent.decision(completion(fields | {"route": "direct", "answer": story}), {1: "q"})
        self.assertEqual(decided[:2], ("direct", story.strip()))
        self.assertIsNone(agent.decision(completion(fields | {"route": "clarify", "answer": story}), {1: "q"}))
        self.assertIsNone(agent.decision(completion(fields | {"route": "direct", "answer": "x" * 3001}), {1: "q"}))
        with patch.object(agent.openrouter, "request_completion",
                          return_value=(completion(fields | {"route": "direct", "answer": story}), 5.0)) as router:
            routes = []
            result = agent.turn(self.db, "Tell me a long story about a lighthouse keeper.", web=False,
                                on_route=routes.append)
        self.assertEqual(result["answer"], story.strip())
        self.assertEqual(routes, [], "a direct answer gets no acknowledgement")
        with patch.object(agent.openrouter, "request_completion", return_value=(completion(
                fields | {"route": "web", "web_clause": 1}), 5.0)), patch.object(
                agent.research, "research", return_value=agent.research.abstain("insufficient_evidence") | {"timing_ms": {}}):
            agent.turn(self.db, PUBLIC_QUESTION, web=True, on_route=routes.append)
        self.assertEqual(routes, ["web"])
        self.assertGreaterEqual(router.call_args.kwargs["max_tokens"], 2048, "the router has room to finish a story")

    def test_an_interruption_during_routing_runs_no_device_action_but_keeps_the_task(self):
        import threading

        from me4_voice import devices as device_actions

        owner = device_actions.Devices()
        self.addCleanup(owner.close)
        fields = {key: "" for key in agent.ROUTE_FIELDS} | {"web_clause": 0, "task_publish": False, "task_edit": False}
        for reply in (fields | {"route": "task", "task_goal": "A tide clock page"},
                      fields | {"route": "action", "action": "set_color", "action_value": "red"}):
            cancelled, submitted = threading.Event(), []

            def router(*args, **kwargs):
                cancelled.set()  # the user barges in while the router decides
                return completion(reply), 5.0

            with patch.object(agent.openrouter, "request_completion", side_effect=router):
                submit = lambda task: submitted.append(task) or {"id": "st-1", "kind": "site_task", "status": "queued"}
                result = agent.turn(self.db, "Please build me a tide clock page, then make the lamp red.", web=False,
                                    tasks=submit, devices=owner, cancelled=cancelled)
            if reply["route"] == "task":  # interruption never cancels work
                self.assertEqual(len(submitted), 1, "the requested task still starts")
            else:
                self.assertEqual((result["status"], result["reason"]), ("abstained", "interrupted"))
                self.assertNotEqual(owner.snapshot()["light"].get("color"), "red", "no device action ran")

    def test_frozen_routing_and_grounding(self):
        cases = [
            ("Hello there", "", route("direct", answer="Hello!"), "direct", "answered", "Hello!", [], (1, 0)),
            ("Calculate 19 * 4", "", None, "utility", "answered", "76", [], (0, 0)),
            (DOCUMENT_QUESTION, "", None, "documents", "answered", WAIT, ["document"], (1, 0)),  # fast path
            (ROUTED_QUESTION, "", route("documents", doc=DOCUMENT_QUESTION), "documents", "answered", WAIT,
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
                def provider(_, content, schema, __, *args, **kwargs):
                    payload = json.loads(content) if isinstance(content, str) else content
                    if schema == "swift_route":
                        self.assertIsNotNone(choice, "this question needs no routing call")
                        self.assertEqual(payload["question"], question)
                        self.assertEqual(payload["recent_turns"], [{"user": prior, "swift": "", "status": "answered"}]
                                         if prior else [])
                        self.assertIs(payload["web_research_available"], True)
                        self.assertEqual(payload["web_clauses"]["1"], question)
                        return choice, 5.0
                    if expected_route == "combined":
                        self.assertEqual(schema, "grounded_answer")
                        evidence = json.loads(payload[0]["text"])["evidence"]
                    else:
                        self.assertEqual(schema, "grounded_quotes")
                        evidence = payload["evidence"]
                    if status == "abstained":
                        return completion({"abstain": True, "quotes": []}), 6.0
                    quotes = [{"id": row["id"], "quote": PUBLIC if row["id"].startswith("W") else WAIT}
                              for row in evidence]
                    return (synthesis(quotes, f"{WAIT}\n{PUBLIC}") if expected_route == "combined" else
                            completion({"abstain": False, "quotes": quotes})), 6.0

                with patch.object(agent.openrouter, "request_completion", side_effect=provider) as model:
                    result = agent.turn(self.db, question, previous_question=prior)
                self.assertEqual((model.call_count, self.search.call_count), calls)
                if self.search.called:
                    self.search.assert_called_once_with(PUBLIC_QUESTION, ())
                self.assertEqual((result["route"], result["status"]), (expected_route, status))
                if answer is not None:
                    expected = answer.replace("\n", " ") if expected_route == "combined" else answer
                    self.assertEqual(result["answer"], expected)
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

    def test_only_the_routing_call_runs_with_minimal_reasoning(self):
        efforts = {}

        def provider(_, content, schema, __, effort="low", **___):
            efforts[schema] = effort
            if schema == "swift_route":
                return route("documents", doc=DOCUMENT_QUESTION), 1.0
            body = json.loads(content)
            return completion({"abstain": False, "quotes": [{"id": body["evidence"][0]["id"], "quote": WAIT}]}), 1.0

        with patch.object(agent.openrouter, "request_completion", side_effect=provider):
            self.assertEqual(agent.turn(self.db, ROUTED_QUESTION, web=False)["status"], "answered")
        self.assertEqual(efforts, {"swift_route": "minimal", "grounded_quotes": "low"})
        body = agent.openrouter.completion_body("p", "c", "swift_route", {}, 64, "minimal")
        self.assertEqual(body["reasoning"], {"effort": "minimal"})

    def test_a_direct_answer_never_reports_an_action_that_did_not_happen(self):
        """Live regression (2026-11-24): "Never mind, forget that." was answered "I've stopped that process."."""
        for text in ("Understood. I've stopped that process.", "Done, I have cancelled it.", "I'll now send it.",
                     "I've forgotten that."):
            with self.subTest(text=text), patch.object(agent.openrouter, "request_completion",
                                                       return_value=(route("direct", answer=text), 1.0)):
                result = agent.turn(self.db, "Never mind, forget that.")
                self.assertEqual((result["route"], result["status"], result["answer"]),
                                 ("direct", "answered", agent.NO_ACTION))
        for text in ("I can help you set timers and build small sites.", "Okay.", "Sure, I'll explain: a pump moves "
                     "fluid.", "Python 3.14 is a set of language changes."):
            with self.subTest(text=text), patch.object(agent.openrouter, "request_completion",
                                                       return_value=(route("direct", answer=text), 1.0)):
                self.assertEqual(agent.turn(self.db, "Hello")["answer"], text, "talk is left alone")
        self.search.assert_not_called()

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

    def test_combined_official_scope_excludes_the_reseller_even_if_search_returns_it(self):
        public = "What is the official AcmeTools beacon guidance?"
        question = f"Compare the Lumen handbook delay with this: {public}"
        self.search.return_value = ({"results": [{"url": "https://reseller.example/acmetools", "raw_content": PUBLIC}],
                                     "usage": {"credits": 1}}, 4.0)
        with patch.object(agent.openrouter, "request_completion", side_effect=[
                (route("combined", doc=DOCUMENT_QUESTION, web=3), 1),
                (completion({"issuer": "AcmeTools", "domain": "acmetools.example"}), 1),
        ]) as model:
            result = agent.turn(self.db, question)
        self.search.assert_called_once_with(public, ("acmetools.example",))
        self.assertEqual((result["status"], result["reason"], result["sources"]),
                         ("abstained", "first_party_unverified", []))
        self.assertEqual(model.call_count, 2)

    def test_explicit_domain_survives_a_web_clause_without_the_domain(self):
        question = "What does AcmeTools recommend? Use acmetools.example."
        official = "https://acmetools.example/guidance"
        self.search.return_value = ({"results": [
            {"url": "https://acmetools.example.reseller.test/ad", "raw_content": "Reseller says 90 seconds."},
            {"url": official, "raw_content": PUBLIC},
        ], "usage": {"credits": 1}}, 4)

        def provider(_, content, name, __, *args, **kwargs):
            if name == "swift_route":
                return route("web", web=2), 1
            [page] = json.loads(content)["evidence"]
            self.assertEqual(page["text"], PUBLIC)
            return completion({"abstain": False, "quotes": [{"id": page["id"], "quote": PUBLIC}]}), 1

        with patch.object(agent.openrouter, "request_completion", side_effect=provider) as model:
            result = agent.turn(self.db, question, previous_question="Tell me about AcmeTools.")
        self.search.assert_called_once_with("What does AcmeTools recommend?", ("acmetools.example",))
        self.assertEqual((result["status"], result["sources"][0]["url"], model.call_count), ("answered", official, 2))

    def test_explicit_standalone_web_fact_skips_router_with_grounding_and_voice_ack(self):
        question = "When was AcmeTools founded? Check acmetools.example."
        official = "https://acmetools.example/history"
        quote = "AcmeTools was founded in 1974."
        self.search.return_value = ({"results": [
            {"url": "https://acmetools.example.reseller.test/ad", "raw_content": "Founded in 1982."},
            {"url": official, "raw_content": quote},
        ], "usage": {"credits": 1}}, 4)
        events = []

        def provider(_, content, schema, __, **kwargs):
            events.append(schema)
            self.assertEqual(schema, "grounded_quotes")
            [page] = json.loads(content)["evidence"]
            self.assertEqual(page["text"], quote)
            return completion({"abstain": False, "quotes": [{"id": page["id"], "quote": quote}]}), 1

        with patch.object(agent.openrouter, "request_completion", side_effect=provider), \
                patch.object(agent.openrouter, "stream_completion", side_effect=AssertionError("No router")):
            result = agent.turn(self.db, question, on_route=events.append,
                                on_text=lambda *_: self.fail("Unverified speech"))
        self.search.assert_called_once_with("When was AcmeTools founded?", ("acmetools.example",))
        self.assertEqual((result["route"], result["answer"], result["sources"][0]["url"]), ("web", quote, official))
        self.assertEqual(events, ["web", "grounded_quotes"])

    def test_explicit_web_bypass_leaves_context_mixed_sources_and_integrations_to_router(self):
        from types import SimpleNamespace

        plain = "When was AcmeTools founded? Check acmetools.example."
        assert agent.explicit_web_fact(self.db, plain, [], None)
        for question in ("When was the IEA founded? Use iea.org.",
                         "How many points did Lando Norris score in the 2024 Formula 1 drivers' standings? Use formula1.com."):
            with self.subTest(question=question):
                self.assertIsNotNone(agent.explicit_web_fact(self.db, question, [], None))
        candidates = (
            plain,  # resolved only with actual conversation
            "What does the Lumen handbook say about beacon restart? Check acmetools.example.",
            "When was AcmeTools founded? What does the Lumen handbook say? Check acmetools.example.",
            "When was the latest commit made? Check github.com.",
            "When was it founded? Check acmetools.example.",
            "What shape is shown in the diagram? Check acmetools.example.",
            "What should I publish? Use acmetools.example.",
            "What documents mention Octavia? Check acmetools.example.",
            "What is my account balance? Check acmetools.example.",
            "When was AcmeTools founded? Check acmetools.example. Build a site.",
        )
        for index, question in enumerate(candidates):
            with self.subTest(question=question):
                history = [{"user": "Tell me about AcmeTools."}] if index == 0 else []
                self.assertIsNone(agent.explicit_web_fact(self.db, question, history, None))
        self.assertIsNone(agent.explicit_web_fact(self.db, plain, [],
                                                 SimpleNamespace(schemas=lambda _: [{"tool": "example"}])))

    def test_web_summary_speaks_prose_and_keeps_original_table_rows(self):
        question = "Summarize the top three finishers and their scores in 2024."
        rows = ["1 | Avery | 37 |", "2 | Morgan | 28 |", "3 | Jordan | 19 |"]
        spoken = "Avery led with 37 points, followed by Morgan with 28 and Jordan with 19."
        standings = "2024 standings " + "section header " * 20 + " ".join(rows)
        self.search.return_value = ({"results": [{"url": "https://example.test/results/2024/standings",
                                                  "raw_content": standings}],
                                     "usage": {"credits": 1}}, 4)
        with patch.object(agent.openrouter, "request_completion", side_effect=[
            (route("web", web=1), 1),
            (synthesis([{"id": "W1", "quote": row} for row in rows], spoken), 1),
        ]) as model:
            result = agent.turn(self.db, question)
        self.assertEqual((result["answer"], model.call_count), (spoken, 2))
        self.assertEqual([source["quote"] for source in result["sources"]], rows)
        self.search.assert_called_once()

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
                (synthesis(quotes, WAIT), 1.0),
            ]):
                result = agent.turn(self.db, COMBINED_QUESTION)
                self.assertEqual((result["status"], result["reason"], result["sources"]),
                                 ("abstained", reason, []))

    def test_combined_says_why_when_search_or_the_model_fails(self):
        from urllib.error import HTTPError

        refusal = HTTPError("https://api.tavily.com/search", 432, "Plan limit", {}, None)
        with patch.object(agent.research, "search", side_effect=agent.research.SearchError(
                "HTTP 432", False, agent.research.SEARCH_REFUSALS[refusal.code])), \
                patch.object(agent.openrouter, "request_completion",
                             return_value=(route("combined", doc=DOCUMENT_QUESTION, web=3), 1.0)):
            result = agent.turn(self.db, COMBINED_QUESTION)
        self.assertEqual((result["status"], result["reason"], result["route"]), ("abstained", "web_failed", "combined"))
        self.assertEqual(result["answer"], "This Swift's web search credits are used up, so nothing was searched.")
        with patch.object(agent.openrouter, "request_completion", side_effect=[
                (route("combined", doc=DOCUMENT_QUESTION, web=3), 1.0), RuntimeError("OpenRouter returned HTTP 503.")]):
            result = agent.turn(self.db, COMBINED_QUESTION)
        self.assertEqual((result["status"], result["reason"]), ("abstained", "model_unavailable"))
        self.assertEqual(result["search_credits"], 1, "the search before the model failure is still counted")

    def test_combined_stops_before_search_when_local_evidence_is_unavailable(self):
        self.original.write_text("The document has changed.", encoding="utf-8")
        with patch.object(agent.openrouter, "request_completion", return_value=(
            route("combined", doc=DOCUMENT_QUESTION, web=3), 1.0)
        ) as model:
            result = agent.turn(self.db, COMBINED_QUESTION)
        self.assertEqual(result["reason"], "source_changed_reingest")
        self.search.assert_not_called()
        model.assert_called_once()


class LocalTimeTests(unittest.TestCase):
    def test_time_and_date_use_the_configured_zone_as_me3_did(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        with patch.dict("os.environ", {"ME4_TIMEZONE": "Asia/Manila"}):
            answer = agent.local_answer("What time is it?")
            hour = datetime.now(ZoneInfo("Asia/Manila")).strftime("%I").lstrip("0")
            self.assertRegex(answer, rf"^It is {hour}:\d\d [AP]M \((PST|\+08)\)\.$")
            self.assertEqual(agent.local_answer("What is the date?"),
                             f"Today is {datetime.now(ZoneInfo('Asia/Manila')):%A, %d %B %Y}.")
        with patch.dict("os.environ", {"ME4_TIMEZONE": "Not/AZone"}):
            self.assertRegex(agent.local_answer("what time is it"), r"^It is \d{1,2}:\d\d [AP]M \(.+\)\.$")


class RoutingContextAndCapabilityTests(unittest.TestCase):
    setUp = AgentTurnTests.setUp
    """The router sees which indexed files match the user's words, the web capability, and bounded context."""

    def run_turn(self, question, *responses, **options):
        payloads = []

        def provider(_, content, schema, __, **___):
            payloads.append((schema, json.loads(content), content))
            return responses[len(payloads) - 1], 1.0

        with patch.object(agent.openrouter, "request_completion", side_effect=provider):
            return agent.turn(self.db, question, **options), payloads

    def cited(self):
        with closing(sqlite3.connect(self.db)) as db:
            return completion({"abstain": False, "quotes": [{"id": db.execute("SELECT id FROM evidence").fetchone()[0],
                                                             "quote": WAIT}]})

    def test_a_plain_document_question_skips_the_router_and_an_abstention_still_reaches_it(self):
        # Live round 4: the router took 0.9-1.7 s before every documents answer.
        result, payloads = self.run_turn("How long must the Lumen beacon wait before restart?", self.cited())
        self.assertEqual([schema for schema, _, _ in payloads], ["grounded_quotes"])
        self.assertEqual((result["route"], result["status"], result["answer"]), ("documents", "answered", WAIT))
        self.assertEqual(result["fast_route"]["file"], "Lumen handbook.md")
        self.assertEqual(result["document_matches"], 1)
        self.assertIsNone(result["timings"]["routing_ms"])
        # The documents could not answer: the router decides as before, and the same question is not asked twice.
        abstain = completion({"abstain": True, "quotes": []}) | {"usage": {"cost": 0.002}}
        question = "How long must the Lumen beacon wait in winter?"
        for choice, expected in ((route("documents", doc=question), "documents"), (route("web", web=1), "web")):
            with self.subTest(route=expected):
                result, payloads = self.run_turn(question, abstain, choice, web=False)
                self.assertEqual([schema for schema, _, _ in payloads], ["grounded_quotes", "swift_route"])
                self.assertEqual((result["route"], result["status"]), (expected, "abstained"))
                self.assertEqual(result["cost_usd"], 0.002, "the abstained fast attempt is counted once")
        # Everything that could need the web, the conversation, a table, a device or a task goes to the router first.
        for question in ("What's the latest guidance on the Lumen beacon restart?",
                         "Compare the Lumen beacon restart wait with the city's benchmark.",
                         "How much longer is the Lumen beacon restart wait than 30 seconds?",
                         "What does the official Lumen website say about the beacon restart wait?",
                         "Build a web page about the Lumen beacon restart wait.",
                         "And how long must it wait before restart?",
                         "What do you think about the Lumen beacon restart wait?",
                         "How long must the Orion beacon wait before restart?"):
            with self.subTest(question=question):
                _, payloads = self.run_turn(question, route("clarify", answer="Which one?"))
                self.assertEqual(payloads[0][0], "swift_route")

    def test_current_public_query_skips_only_the_redundant_router_round_trip(self):
        question = "Latest news about the Raspberry Pi 5?"
        sourced = {"status": "answered", "answer": "A recent report says …", "sources": [
            {"id": "W1", "url": "https://example.test/news", "quote": "A recent report says …"}],
            "timing_ms": {"total": 7.0}}
        routes = []
        with patch.object(agent.research, "research", return_value=sourced) as web_call, \
                patch.object(agent.openrouter, "request_completion", side_effect=AssertionError("router must be skipped")):
            result = agent.turn(self.db, question, web=True, on_route=routes.append)
        self.assertEqual((result["route"], result["status"], result["sources"]),
                         ("web", "answered", sourced["sources"]))
        self.assertIsNone(result["timings"]["routing_ms"])
        self.assertEqual(routes, ["web"], "the immediate chime/ack path is retained")
        web_call.assert_called_once_with(question)

        # A current-looking query that matches local material stays with the contextual router.
        _, payloads = self.run_turn("What's the latest guidance on the Lumen beacon restart?",
                                    route("clarify", answer="Which guidance?"))
        self.assertEqual(payloads[0][0], "swift_route")
        _, payloads = self.run_turn("Latest news about the Raspberry Pi 5 and build a site about it.",
                                    route("clarify", answer="What should the site contain?"))
        self.assertEqual(payloads[0][0], "swift_route", "compound research/build requests keep agent routing")

        direct, _ = self.run_turn("What is the capital of Australia?", route("direct", answer="Canberra."))
        self.assertEqual((direct["route"], direct["answer"]), ("direct", "Canberra."),
                         "stable facts still follow G4's verified router policy")

    def test_contextual_web_cannot_read_parent_territory_as_requested_city(self):
        question = "And what's its current population?"
        prior = [{"user": "What is the capital of Australia?", "swift": "Canberra.", "status": "answered",
                  "route": "direct"}]
        city = "Canberra city had an estimated population of 400,000 residents."
        region = "The ACT territory including Canberra had a population of 490,000."
        choice = {key: "" for key in agent.ROUTE_FIELDS} | {
            "route": "web", "web_clause": 1, "web_subject": "Canberra", "task_publish": False, "task_edit": False}
        self.search.return_value = ({"results": [{"url": URL, "raw_content": f"{region} {city}",
                                                  "published_date": agent.datetime.now(agent.UTC).date().isoformat()}],
                                     "usage": {"credits": 1}}, 4)
        with patch.object(agent.openrouter, "request_completion", side_effect=[
            (completion(choice), 1),
            (completion({"abstain": False, "quotes": [{"id": "W1", "quote": region}]}), 1),
            (completion({"abstain": False, "quotes": [{"id": "W1", "quote": city}]}), 1),
        ]) as model:
            result = agent.turn(self.db, question, history=prior)
        self.assertEqual((result["route"], result["status"], result["answer"]), ("web", "answered", city))
        self.assertEqual((result["sources"][0]["quote"], model.call_count), (city, 3))
        # "current" is time-sensitive, so the first fallback (news) is searched alongside, with the same scoped query
        self.assertEqual(sorted(map(str, self.search.call_args_list)), sorted(map(str, [
            unittest.mock.call(f"Canberra: {question}", ()),
            unittest.mock.call(f"Canberra: {question}", (), topic="news", time_range="year")])))

    def test_document_agreement_reuses_g15_verified_path_instead_of_agent_routing(self):
        from me4_voice.index import ingest

        other = self.original.parent / "Assurance report.md"
        self.original.write_text(f"{WAIT}\n\n2025 annual reported amount was 18 units.\n", encoding="utf-8")
        other.write_text("# Assurance report\n\n2025 annual reported amount was 16 units.\n", encoding="utf-8")
        with closing(sqlite3.connect(self.db)) as db:
            ingest(db, self.original.parent)
        question = "Do the reports agree on the 2025 reported amount?"
        self.assertGreaterEqual(len({row["file"] for row in agent.document_probe(self.db, question)}), 2)
        verified = {"status": "answered", "answer": "The reports disagree: one says 18 and the other 16.",
                    "sources": [{"id": "a", "path": str(self.original), "locator": "lines 5–5",
                                 "quote": "2025 annual reported amount was 18 units."},
                                {"id": "b", "path": str(other), "locator": "lines 3–3",
                                 "quote": "2025 annual reported amount was 16 units."}]}
        with patch.object(agent, "ask_sync", return_value=verified) as answer, \
                patch.object(agent.openrouter, "request_completion", side_effect=AssertionError("router must be skipped")):
            result = agent.turn(self.db, question, web=False)
        self.assertEqual((result["route"], result["status"], result["answer"]),
                         ("documents", "answered", verified["answer"]))
        self.assertEqual(result["sources"], verified["sources"])
        self.assertTrue(result["fast_route"]["agreement"])
        answer.assert_called_once_with(self.db, question, None)

    def test_document_subjects_route_without_a_document_cue_and_no_text_reaches_the_router(self):
        question = "Tell me how long the beacon must wait before restart."
        result, payloads = self.run_turn(question, route("documents", doc=question), self.cited())
        schema, routing, content = payloads[0]
        self.assertEqual(schema, "swift_route")
        self.assertEqual(routing["document_matches"], [{"file": "Lumen handbook.md", "locator": "Restart (lines 3–3)",
                                                        "matched_words": ["beacon", "must", "wait", "before", "restart"]}])
        self.assertNotIn("41", content, "routing sees file names, locators and the user's words, not document text")
        self.assertEqual((result["route"], result["status"], result["answer"]), ("documents", "answered", WAIT))
        self.assertEqual(result["document_matches"], 1)
        _, routing, _ = self.run_turn("Hello, how are you?", route("direct", answer="I'm well, thanks."))[1][0]
        self.assertEqual(routing["document_matches"], [])

    def test_a_task_reply_with_unused_answer_and_reference_still_starts_the_task(self):
        reply = completion({"route": "task", "answer": "I'll make the heading bigger on your tide clock site.",
                            "document_query": "", "web_clause": 0, "task_goal": "Make the heading bigger.",
                            "task_publish": False, "task_edit": True, "task_repository": "", "action": "",
                            "action_value": "", "task_op": "", "task_ref": "tide clock"})
        route, answer, _, _, task = agent.decision(reply, agent.web_clauses("Also make the heading bigger."), False)
        self.assertEqual((route, answer, task), ("task", "", {"goal": "Make the heading bigger.", "publish": False,
                                                               "edit": True}))

    def test_the_router_knows_which_github_reads_are_connected(self):
        from types import SimpleNamespace

        _, payloads = self.run_turn("What are the latest commits in my tide-clock repository?",
                                    route("clarify", answer="GitHub reading is not set up."))
        self.assertEqual(payloads[0][1]["github_reads"], [])
        reads = SimpleNamespace(tools={"list_commits": None, "get_me": None})
        _, payloads = self.run_turn("What are the latest commits in my tide-clock repository?",
                                    route("clarify", answer="Which one?"), reads=reads)
        self.assertEqual(payloads[0][1]["github_reads"], ["get_me", "list_commits"])
        self.assertIn("github_reads", agent.ROUTE_PROMPT)

    def test_a_follow_up_to_a_document_answer_is_probed_with_the_question_it_continues(self):
        # Live 2026-11-26: the follow-up shared no words with the manual, so the router saw no match and chose web.
        prior = {"user": "How long must the Lumen beacon wait before restart?", "swift": "41 seconds.",
                 "status": "answered", "route": "documents"}
        _, payloads = self.run_turn("And is it the same after a reset?", route("documents", doc=DOCUMENT_QUESTION),
                                    self.cited(), history=[prior])
        routing = payloads[0][1]
        self.assertEqual([m["file"] for m in routing["document_matches"]], ["Lumen handbook.md"])
        self.assertEqual(routing["recent_turns"][-1]["route"], "documents")
        for earlier in ({**prior, "route": "web"}, {**prior, "status": "abstained"}):
            _, payloads = self.run_turn("And is it the same after a reset?", route("clarify", answer="Which one?"),
                                        history=[earlier])
            self.assertEqual(payloads[0][1]["document_matches"], [], "only answered document turns are continued")
        _, payloads = self.run_turn("Is the weather nice today?", route("direct", answer="I can't tell."),
                                    history=[prior])
        self.assertEqual(payloads[0][1]["document_matches"], [], "a new question is probed on its own words")

    def test_ambiguous_router_can_still_ground_a_document_followup(self):
        prior = {"user": DOCUMENT_QUESTION, "swift": WAIT, "status": "answered", "route": "documents"}
        question = "Can you repeat how long to wait before restarting it?"
        for choice in (route("clarify", answer="Which one?"), route("direct", answer="12 seconds."), route("web", web=1)):
            with self.subTest(choice=choice):
                voiced = []
                result, payloads = self.run_turn(question, choice, self.cited(), history=[prior],
                                                on_text=lambda *items: voiced.append(items))
                self.assertEqual((result["status"], result["answer"]), ("answered", WAIT))
                self.assertEqual(result["sources"][0]["locator"], "Restart (lines 3–3)")
                self.assertIn(question, payloads[1][1]["question"])
                self.assertIn(DOCUMENT_QUESTION, payloads[1][1]["question"])
                self.assertEqual(voiced, [], "the unchecked direct reply never reaches audio")
                self.search.assert_not_called()

    def test_without_web_credentials_swift_reports_the_limit_or_answers_from_cited_documents(self):
        self.web.return_value = False
        result, payloads = self.run_turn("Who won the 2026 World Cup?", route("web", web=1))
        self.assertIs(payloads[0][1]["web_research_available"], False)
        self.assertEqual((result["route"], result["status"], result["reason"], result["answer"]),
                         ("web", "abstained", "web_unavailable", agent.WEB_UNAVAILABLE))
        # The room failure: a document question routed to the web on a Pi without Tavily.
        question = ROUTED_QUESTION
        result, payloads = self.run_turn(question, route("web", web=1), self.cited())
        self.assertEqual((result["route"], result["status"], result["fallback"]), ("documents", "answered", "web_unavailable"))
        self.assertEqual(result["sources"][0]["quote"], WAIT)
        # A document question the router sent to combined (live round 5) is answered from the documents too.
        question = "How long must the Lumen beacon wait? And the Orion beacon?"
        result, _ = self.run_turn(question, route("combined", doc=question, web=2), self.cited())
        self.assertEqual((result["route"], result["status"], result["fallback"]), ("documents", "answered", "web_unavailable"))
        result, _ = self.run_turn(question, route("combined", doc=question, web=2),
                                  completion({"abstain": True, "quotes": []}))
        self.assertEqual((result["route"], result["reason"]), ("combined", "web_unavailable"))
        self.search.assert_not_called()

    def test_a_web_provider_failure_is_an_abstention_not_an_error(self):
        self.search.side_effect = RuntimeError("Tavily returned HTTP 503.")
        result, _ = self.run_turn("Who won the 2026 World Cup?", route("web", web=1))
        self.assertEqual((result["status"], result["reason"]), ("abstained", "web_failed"))
        result, _ = self.run_turn(ROUTED_QUESTION, route("web", web=1), self.cited())
        self.assertEqual((result["route"], result["fallback"], result["answer"]), ("documents", "web_web_failed", WAIT))

    def test_context_is_bounded_and_carries_corrections_and_interruptions(self):
        history = [{"user": f"Question {n}", "swift": "x" * 500, "status": "answered"} for n in range(5)]
        history.append({"user": DOCUMENT_QUESTION, "swift": "", "status": "interrupted"})
        correction = "No, I meant the restart wait for the beacon."
        result, payloads = self.run_turn(correction, route("documents", doc=DOCUMENT_QUESTION), self.cited(),
                                         history=history)
        turns = payloads[0][1]["recent_turns"]
        self.assertEqual([t["user"] for t in turns], ["Question 3", "Question 4", DOCUMENT_QUESTION])
        self.assertEqual([len(t["swift"]) for t in turns], [agent.CONTEXT_ANSWER_CHARS, agent.CONTEXT_ANSWER_CHARS, 0])
        self.assertEqual(turns[-1]["status"], "interrupted")
        self.assertEqual(result["answer"], WAIT)
