"""Time-aware research against frozen, dated sources (Tavily and model doubles; no provider calls).

Regression cases from ME3's recorded research failures: a wrong-year answer for a 2026 election, a "latest"
answer from old pages, failed retrievals, unsupported claims and unbounded fallback.
"""

from datetime import date
import json
import re
import unittest
from unittest.mock import patch

from me4_voice import research

TODAY = date(2026, 11, 24)
ELECTION_2024 = {"url": "https://archive.example/mi-2024", "published_date": "Wed, 06 Nov 2024 09:00:00 GMT",
                 "content": "Abdul El-Sayed won the 2026 Senate race",  # a misleading snippet
                 "raw_content": "Michigan Senate results, November 6, 2024. Elissa Slotkin won the 2024 Senate election "
                                "in Michigan, defeating Mike Rogers."}
ELECTION_2026 = {"url": "https://news.example/mi-2026", "published_date": "2026-11-04",
                 "raw_content": "Election night, November 4, 2026. Abdul El-Sayed won the 2026 U.S. Senate election "
                                "in Michigan, according to the Associated Press."}
ARTEMIS_OLD = {"url": "https://space.example/artemis-2025", "published_date": "2025-03-02",
               "raw_content": "March 2, 2025: NASA is targeting 2026 for Artemis II."}
ARTEMIS_NEW = {"url": "https://nasa.example/artemis-update", "published_date": "2026-11-18",
               "raw_content": "November 18, 2026. NASA completed the Artemis II crew recovery review this week."}
BLOCKED = {"url": "https://paywalled.example/story", "raw_content": None, "content": "Page returned 403"}


class FakeTavily:
    def __init__(self, *responses):
        self.responses, self.plans = list(responses), []

    def __call__(self, question, domains=(), **plan):
        self.plans.append(plan)
        reply = self.responses.pop(0) if self.responses else []
        if isinstance(reply, Exception):
            raise reply
        return {"results": reply, "usage": {"credits": 2 if plan.get("depth") == "advanced" else 1}}, 12.0


def model_quoting(pattern):
    """A selector double: quotes the first sentence matching pattern from the evidence it is given, else abstains."""
    calls = []

    def complete(question, evidence):
        calls.append({"question": question, "ids": [row["id"] for row in evidence]})
        for row in evidence:
            for sentence in re.split(r"(?<=\.)\s+", row["text"]):
                if re.search(pattern, sentence):
                    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                        {"abstain": False, "quotes": [{"id": row["id"], "quote": sentence}]})}}], "usage": {}}, 30.0
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
            {"abstain": True, "quotes": []})}}], "usage": {}}, 30.0
    complete.calls = calls
    return complete


class TimeAwareResearchTests(unittest.TestCase):
    def run_research(self, question, tavily, model):
        with patch.object(research, "search", tavily), patch.object(research, "complete", model):
            return research.research(question, today=TODAY)

    def test_question_periods(self):
        self.assertEqual(research.period("What's the latest Artemis update?", TODAY),
                         {"window_days": None, "recent": True, "years": []})
        self.assertEqual(research.period("Who won the 2026 Senate election in Michigan?", TODAY),
                         {"window_days": None, "recent": False, "years": [2026]})
        self.assertEqual(research.period("What happened in the markets today?", TODAY)["window_days"], 3)
        self.assertEqual(research.period("Any rain in Cebu this week?", TODAY)["window_days"], 8)
        for text in ("Explain photosynthesis", "How do I update pip?", "What does update frequency mean?"):
            self.assertEqual(research.period(text, TODAY), {"window_days": None, "recent": False, "years": []}, text)

    def test_wrong_year_evidence_is_rejected_and_the_fallback_finds_the_right_year(self):
        tavily = FakeTavily([ELECTION_2024, BLOCKED], [ELECTION_2026])
        model = model_quoting(r"won the")
        result = self.run_research("Who won the 2026 Senate election in Michigan?", tavily, model)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["sources"][0]["url"], ELECTION_2026["url"])
        self.assertIn("Abdul El-Sayed won the 2026", result["answer"])
        self.assertEqual((result["sources"][0]["date"], result["sources"][0]["date_basis"]), ("2026-11-04", "published"))
        self.assertEqual(result["provider_requests"], {"tavily": 2, "openrouter": 1},
                         "the 2024-only page never reached the model; the misleading snippet was never evidence")
        self.assertEqual(tavily.plans[1], {"depth": "advanced", "exclude": ["archive.example"]})

    def test_a_wrong_year_quote_from_a_mixed_page_is_rejected(self):
        mixed = {"url": "https://wiki.example/mi", "raw_content": "In 2026 the seat is contested again. "
                 + "Background paragraph. " * 30 + "Elissa Slotkin won the 2024 Senate election in Michigan."}
        result = self.run_research("Who won the 2026 Senate election in Michigan?", FakeTavily([mixed], []),
                                   model_quoting(r"won the 2024"))
        self.assertEqual(result["reason"], "wrong_period_evidence", "an empty second search keeps the real reason")
        self.assertEqual([a["outcome"] for a in result["attempts"]],
                         ["wrong_period_evidence", "no_new_sources", "no_new_sources"],
                         "two different plans that add nothing end the search")

    def test_latest_questions_skip_stale_pages_without_a_model_call_then_use_dated_news(self):
        tavily = FakeTavily([ARTEMIS_OLD], [ARTEMIS_NEW])
        model = model_quoting(r"Artemis")
        result = self.run_research("What's the latest NASA Artemis update?", tavily, model)
        self.assertEqual((result["status"], result["as_of"]), ("answered", "2026-11-18"))
        self.assertEqual(tavily.plans, [{}, {"topic": "news", "time_range": "year"}])
        self.assertEqual(len(model.calls), 2, "the old answer earned one search for newer sources")
        self.assertIn("Source dates by evidence ID", model.calls[0]["question"])
        self.assertNotIn("possibly_outdated", result)
        self.assertEqual(result["answer"], "NASA completed the Artemis II crew recovery review this week.",
                         "the newer source replaces the old one, without an age caveat")

    def test_old_latest_evidence_is_answered_with_its_age_never_as_current(self):
        result = self.run_research("What's the latest NASA Artemis update?", FakeTavily([ARTEMIS_OLD], []),
                                   model_quoting(r"Artemis"))
        self.assertEqual((result["status"], result["as_of"], result["possibly_outdated"]), ("answered", "2025-03-02", True))
        self.assertTrue(result["answer"].startswith("The newest source I found is from 2 March 2025, so there may be "
                                                    "newer information. "), result["answer"])
        self.assertEqual(result["provider_requests"], {"tavily": 3, "openrouter": 1})

    def test_hard_windows_drop_old_pages_before_the_model(self):
        old = {"url": "https://markets.example/a", "published_date": "2026-11-10", "raw_content": "Stocks rose 2%."}
        model = model_quoting(r"rose")
        result = self.run_research("What happened to stocks today?", FakeTavily([old], [old]), model)
        self.assertEqual((result["reason"], result["provider_requests"]), ("stale_evidence", {"tavily": 3, "openrouter": 0}))
        self.assertEqual(result["answer"], "I only found older sources; the newest is from 10 November 2026, so I "
                                           "can't confirm the current answer.")
        undated = {"url": "https://markets.example/live", "raw_content": "Live blog from the trading floor, all day. Stocks rose 1% on November 24, 2026."}
        result = self.run_research("What happened to stocks today?", FakeTavily([undated]), model_quoting(r"rose"))
        self.assertEqual((result["status"], result["sources"][0]["date_basis"]), ("answered", "event"),
                         "an undated page counts only through a dated quote")

    def test_recoverable_failures_retry_once_and_unrecoverable_ones_stop(self):
        tavily = FakeTavily(research.SearchError("Tavily returned HTTP 502.", True), [ELECTION_2026])
        result = self.run_research("Who won the 2026 Senate election in Michigan?", tavily, model_quoting("won the"))
        self.assertEqual((result["status"], len(tavily.plans)), ("answered", 2))
        tavily = FakeTavily(research.SearchError("Tavily returned HTTP 401.", False), [ELECTION_2026])
        result = self.run_research("Who won the 2026 Senate election in Michigan?", tavily, model_quoting("won the"))
        self.assertEqual((result["reason"], len(tavily.plans)), ("search_failed", 1))
        self.assertEqual(result["answer"], "Web search failed, so I couldn't verify a public answer.")

    def test_unsupported_claims_and_conflicts_abstain_within_bounds(self):
        def invents(question, evidence):
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"abstain": False, "quotes": [{"id": evidence[0]["id"], "quote": "Abdul El-Sayed won in a landslide"}]})}}],
                "usage": {}}, 20.0
        tavily = FakeTavily([ELECTION_2026], [ELECTION_2026])
        result = self.run_research("Who won the 2026 Senate election in Michigan?", tavily, invents)
        self.assertEqual((result["reason"], result["provider_requests"]), ("unsupported_quote", {"tavily": 3, "openrouter": 2}),
                         "one same-evidence retry; then two searches that add nothing new end the search")
        self.assertNotIn("rejected_quote", result, "diagnostics never reach the answer")
        result = self.run_research("Who won the 2026 Senate election in Michigan?", FakeTavily([ELECTION_2026], [ELECTION_2026]),
                                   model_quoting(r"^$"))
        self.assertEqual(result["reason"], "insufficient_evidence")
        self.assertEqual([a["outcome"] for a in result["attempts"]],
                         ["insufficient_evidence", "no_new_sources", "no_new_sources"], "bounded, and no re-reading")

    def test_a_latest_answer_from_an_older_page_yields_to_a_newer_page_in_the_same_results(self):
        # Live 2026-11-24: an April page was quoted for "latest Artemis news" while an ESA page dated 1 November
        # was in the same results.
        april = {"url": "https://nasa.example/splashdown", "published_date": "2026-04-22",
                 "raw_content": "April 22, 2026. The Artemis II crew splashed down on April 10."}
        esa = {"url": "https://esa.example/artemis", "published_date": "2026-11-01",
               "raw_content": "1 November 2026. ESA delivered the second European Service Module for Artemis III."}
        unrelated = {"url": "https://news.example/other", "published_date": "2026-11-20",
                     "raw_content": "November 20, 2026. A new comet was named."}

        def prefers_april(question, evidence):  # the bad choice when April is offered, otherwise the newest match
            prefers_april.calls.append([row["id"] for row in evidence])
            for row in sorted(evidence, key=lambda row: "splashed" not in row["text"]):
                if "Artemis" in row["text"]:
                    quote = re.split(r"(?<=\.)\s+", row["text"])[1]
                    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                        {"abstain": False, "quotes": [{"id": row["id"], "quote": quote}]})}}],
                        "usage": {"total_tokens": 10, "cost": 0.001}}, 30.0
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"abstain": True, "quotes": []})}}], "usage": {"total_tokens": 10, "cost": 0.001}}, 30.0
        prefers_april.calls = []
        tavily = FakeTavily([april, esa, unrelated])
        result = self.run_research("What's the latest news on Artemis?", tavily, prefers_april)
        self.assertEqual((result["status"], result["as_of"], result["superseded"]), ("answered", "2026-11-01",
                                                                                     "2026-04-22"))
        self.assertIn("European Service Module", result["answer"])
        self.assertEqual(prefers_april.calls, [["W3", "W2", "W1"], ["W3", "W2"]], "newest first, then newer only")
        self.assertEqual(result["provider_requests"], {"tavily": 1, "openrouter": 2},
                         "the verified answer makes a fallback search unnecessary")
        self.assertEqual(result["usage"]["openrouter"][0]["cost"], 0.002, "both selections are metered")

        tavily = FakeTavily([april, unrelated], [])
        result = self.run_research("What's the latest news on Artemis?", tavily, prefers_april)
        self.assertEqual(result["as_of"], "2026-04-22", "a newer page that doesn't answer leaves the older answer")
        self.assertTrue(result["answer"].startswith("The newest source I found is from 22 April 2026"))

    def test_a_past_week_search_starts_filtered_and_does_not_prefetch(self):
        tavily = FakeTavily([ARTEMIS_NEW])
        result = self.run_research("What happened with Artemis in the past week?", tavily, model_quoting("completed"))
        self.assertEqual(result["status"], "answered")
        self.assertEqual(tavily.plans, [{"topic": "news", "time_range": "week"}])

    def test_recent_publication_cannot_date_an_old_event(self):
        recap = {"url": "https://flight.example/recap", "published_date": "2026-11-24",
                 "raw_content": "The crew landed on November 12, 2026."}
        result = self.run_research("When did the crew land in the past seven days?", FakeTavily([recap]),
                                   model_quoting("landed"))
        self.assertEqual(result["reason"], "stale_evidence")

        recap["raw_content"] = "The crew landed on November 20, 2026."
        result = self.run_research("When did the crew land in the past seven days?", FakeTavily([recap]),
                                   model_quoting("landed"))
        source, = result["sources"]
        self.assertEqual(source["published_date"], "2026-11-24")
        self.assertEqual((source["date_basis"], source["event_date"]), ("event", "2026-11-20"))

    def test_release_date_excerpt_does_not_inherit_the_page_publication_date(self):
        release = {"url": "https://editor.example/release/232", "published_date": "2026-11-23",
                   "raw_content": "Editor 2.3.2 Release date: November 20, 2026"}
        model = model_quoting("November 20")
        def date_only(question, packet, *, max_tokens):
            self.assertEqual(max_tokens, 384)
            return model(question, [row | {"text": "November 20, 2026"} for row in packet])
        result = self.run_research("When was Editor 2.3.2 released?", FakeTavily([release]), date_only)
        citation, = result["sources"]
        self.assertEqual((citation["date"], citation["date_basis"], citation["published_date"]),
                         ("2026-11-20", "event", "2026-11-23"))

    def test_a_superseded_version_cannot_answer_a_current_release_question(self):
        archive = {"url": "https://editor.example/release/231",
                   "raw_content": "Editor 2.3.1 has been superseded by 2.3.2. Editor 2.3.1 released today."}
        result = self.run_research("What is the latest stable release of Editor?", FakeTavily([archive]),
                                   model_quoting("2.3.1 released"))
        self.assertEqual(result["reason"], "superseded_release")

    def test_searching_continues_while_it_can_help_and_stops_at_the_global_bounds(self):
        stale = [{"url": f"https://old{n}.example/a", "published_date": "2025-01-0%d" % (n + 1),
                  "raw_content": f"January {n + 1}, 2025. The Falcon {n} update shipped."} for n in range(6)]
        tavily = FakeTavily(*[[page] for page in stale])
        model = model_quoting(r"update shipped")
        result = self.run_research("What's the latest Falcon update?", tavily, model)
        self.assertEqual(len(tavily.plans), 3, "old answers earn more searches until the credit cap (1+1+2, then 2)")
        self.assertEqual(tavily.plans[1:], [{"topic": "news", "time_range": "year"},
                                            {"depth": "advanced", "time_range": "month"}])
        self.assertEqual(len({json.dumps(plan, sort_keys=True) for plan in tavily.plans}), len(tavily.plans),
                         "never the same plan twice")
        self.assertTrue(result["possibly_outdated"])
        self.assertEqual(result["as_of"], "2025-01-03", "the newest verified answer is kept")

        def fails(question, evidence):
            raise RuntimeError("OpenRouter returned HTTP 503.")
        with patch.object(research, "search", FakeTavily([stale[0]], [ARTEMIS_NEW])), \
                patch.object(research, "complete", side_effect=[model("q", research.retain_sources([stale[0]])),
                                                                RuntimeError("OpenRouter returned HTTP 503.")]):
            kept = research.research("What's the latest Falcon update?", today=TODAY)
        self.assertEqual((kept["status"], kept["as_of"]), ("answered", "2025-01-01"),
                         "a model failure keeps the answer already verified")
        self.assertEqual(kept["attempts"][-1]["outcome"], "model_failed")
        with patch.object(research, "search", FakeTavily([stale[0]])), patch.object(research, "complete", fails):
            failed = research.research("What's the latest Falcon update?", today=TODAY)
        self.assertEqual((failed["reason"], failed["answer"]), ("model_unavailable", "The language model was "
                                                                "unavailable, so I couldn't verify a public answer."))

    def test_tavily_refusals_are_named_and_a_rate_limit_is_retried_once(self):
        for code, spoken in ((432, "This Swift's web search credits are used up, so nothing was searched."),
                             (401, "Web search rejected this Swift's key, so nothing was searched.")):
            error = research.HTTPError("https://api.tavily.com/search", code, "refused", {}, None)
            with self.subTest(code=code), patch.object(research, "api_key", return_value="k"), \
                    patch.object(research, "build_opener") as opener:
                opener.return_value.open.side_effect = error
                with self.assertRaises(research.SearchError) as raised:
                    research.search("q")
                self.assertEqual((raised.exception.recoverable, raised.exception.spoken), (False, spoken))
                result = self.run_research("Who won the 2026 Senate election in Michigan?",
                                           FakeTavily(raised.exception), model_quoting("won the"))
                self.assertEqual((result["reason"], result["answer"]), ("search_failed", spoken))
        limited = research.SearchError("Tavily returned HTTP 429.", True)
        result = self.run_research("Who won the 2026 Senate election in Michigan?",
                                   FakeTavily(limited, [ELECTION_2026]), model_quoting("won the"))
        self.assertEqual((result["status"], len(result["attempts"])), ("answered", 2))

    def test_quotes_tolerate_only_whitespace_and_a_rejected_quote_gets_one_retry_on_the_same_pages(self):
        joined = {"url": "https://results.example/senate", "raw_content": "Updates. November 4, 20261:15 AM: Abdul "
                  "El-Sayed (D) won the Michigan U.S. Senate election. More results follow."}
        evidence = research.retain_sources([joined])

        def quoting(text):
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"abstain": False, "quotes": [{"id": "W1", "quote": text}]})}}], "usage": {}}
        spaced = research.verify(quoting("November 4, 2026 1:15 AM: Abdul El-Sayed (D) won the Michigan U.S. Senate "
                                         "election."), evidence)
        self.assertEqual(spaced["sources"][0]["quote"], "November 4, 20261:15 AM: Abdul El-Sayed (D) won the "
                         "Michigan U.S. Senate election.", "the page's own span is cited, not the model's")
        for altered in ("Abdul El-Sayed (D) won the Michigan Senate election.", "Abdul El Sayed (D) won the Michigan",
                        "El-Sayed (D) won the Michigan U.S. Senate election. More results follow. Recount"):
            with self.subTest(altered=altered):
                self.assertEqual(research.verify(quoting(altered), evidence)["reason"], "unsupported_quote")
        replies = iter([quoting("Abdul El-Sayed won the Michigan Senate seat."),
                        quoting("Abdul El-Sayed (D) won the Michigan U.S. Senate election.")])
        prompts = []

        def corrects(question, rows):
            prompts.append(question)
            return next(replies), 20.0
        result = self.run_research("Who won the 2026 U.S. Senate election in Michigan?", FakeTavily([joined]), corrects)
        self.assertEqual((result["status"], result["provider_requests"]), ("answered", {"tavily": 1, "openrouter": 2}))
        self.assertIn("is not exact text of W1", prompts[1])

    def test_dates_from_feeds_and_page_text(self):
        body = "Story text. " * 60
        pages = {
            "feed date": ("no dates", "Tue, 18 Nov 2026 10:00:00 GMT", ("2026-11-18", "published")),
            "cued update beats publication": ("By A. Writer. Published: 2 March 2025. Updated: November 3, 2026. " + body,
                                              None, ("2026-11-03", "updated")),
            "feed publication, older header update ignored": ("Updated 2026-01-02. " + body, "2026-05-01",
                                                              ("2026-05-01", "published")),
            "dateline": ("November 4, 2026 — Election night. " + body, None, ("2026-11-04", "published")),
            "footer date": (body + "Copyright. Page generated November 23, 2026.", None, (None, None)),
            "sidebar of related stories": ("Artemis news. " + body + "Related: November 20, 2026 Mars update.", None,
                                           (None, None)),
            "body event date": ("Background. " + body + "The launch happened on October 1, 2026.", None, (None, None)),
            "future date": ("Updated: 1 January 2030. " + body, None, (None, None)),
        }
        for name, (text, feed, expected) in pages.items():
            with self.subTest(name):
                [row] = research.dated([{"id": "W1", "url": "u", "text": text, "published_date": feed}], TODAY)
                self.assertEqual((row["date"], row["date_basis"]), expected)

    def test_year_questions_need_the_year_in_the_quote_not_just_a_recent_page(self):
        recap = {"url": "https://recap.example/x", "published_date": "2026-01-15",
                 "raw_content": "Looking back. Elissa Slotkin won the 2024 Senate election in Michigan."}
        result = self.run_research("Who won the 2026 Senate election in Michigan?", FakeTavily([recap], []),
                                   model_quoting(r"won the 2024"))
        self.assertEqual(result["status"], "abstained")
        self.assertEqual(result["attempts"][0]["outcome"], "wrong_period_evidence")
        undated_year = {"url": "https://ap.example/mi", "published_date": "2026-11-05",
                        "raw_content": "Abdul El-Sayed won the U.S. Senate election in Michigan."}
        result = self.run_research("Who won the 2026 Senate election in Michigan?", FakeTavily([undated_year]),
                                   model_quoting(r"won the"))
        self.assertEqual(result["status"], "answered", "no year in the quote: the page's own 2026 date grounds it")

    def test_latest_from_undated_pages_is_declined_and_conflicts_reach_the_selector_with_dates(self):
        undated = {"url": "https://blog.example/p", "raw_content": "The newest model is Falcon 2."}
        result = self.run_research("What is the latest Falcon model?", FakeTavily([undated], [undated]),
                                   model_quoting(r"newest"))
        self.assertEqual((result["reason"], result["answer"]), ("undated_evidence", "I found sources, but none is "
                                                                "dated, so I can't tell whether this is the latest."))
        older = {"url": "https://a.example/r", "published_date": "2026-09-01", "raw_content": "The rate is 4.0%."}
        newer = {"url": "https://b.example/r", "published_date": "2026-11-20", "raw_content": "The rate is now 3.75%."}
        model = model_quoting(r"3\.75")
        result = self.run_research("What is the current ECB deposit rate?", FakeTavily([older, newer, BLOCKED]), model)
        self.assertEqual((result["status"], result["as_of"]), ("answered", "2026-11-20"))
        self.assertIn('"W2": "published 2026-11-20", "W1": "published 2026-09-01"', model.calls[0]["question"])
        self.assertEqual(model.calls[0]["ids"], ["W2", "W1"], "newest first; the blocked page never became evidence")


try:
    from me4_voice.voice_server import spoken
except ImportError:
    spoken = None


@unittest.skipIf(spoken is None, "voice requirements not installed")
class SpokenDateTests(unittest.TestCase):
    def test_spoken_citations_carry_the_source_date(self):
        result = {"status": "answered", "answer": "NASA completed the review.",
                  "sources": [{"url": ARTEMIS_NEW["url"], "quote": "x", "date": "2026-11-18", "date_basis": "published"}]}
        self.assertEqual(spoken(result), "NASA completed the review. That is from nasa.example (published 18 November 2026).")


class FollowUpTests(unittest.TestCase):
    def test_release_date_follow_up_keeps_the_verified_version_and_publisher(self):
        from me4_voice import agent

        prior = {"user": "What is the latest stable release of Editor? Use editor.example.",
                 "swift": "Latest Editor Release - Editor 2.3.2", "route": "web", "status": "answered"}
        reply = {"status": "answered", "answer": "Release date: November 18, 2026", "sources": []}
        with patch.object(agent, "public_research", return_value=reply) as lookup, \
                patch.object(agent.openrouter, "request_completion") as router:
            result = agent.turn(":memory:", "And when was it released?", history=[prior], web=True)
        self.assertEqual(result["route"], "web")
        lookup.assert_called_once_with("When was Editor 2.3.2 released?", prior["user"])
        router.assert_not_called()
        self.assertIsNone(research.release_followup("And when was it released?",
                                                    prior | {"swift": "2.3.2 and 2.2.9"}))

    def test_research_follow_up_offers_the_earlier_public_question_as_a_clause(self):
        import sqlite3
        import tempfile
        from contextlib import closing
        from pathlib import Path

        from me4_voice import agent
        from me4_voice.index import EVIDENCE_SCHEMA

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "documents.sqlite"
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute(EVIDENCE_SCHEMA)
            history = [{"user": "Who won the 2026 Senate election in Michigan?", "swift": "Abdul El-Sayed.",
                        "status": "answered", "route": "web"}]
            seen = {}

            def router(prompt, content, name, schema, **kwargs):
                clauses = json.loads(content)["web_clauses"]
                seen["clauses"] = clauses
                number = next(int(k) for k, v in clauses.items() if v.startswith("Who won"))
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                    "route": "web", "answer": "", "document_query": "", "web_clause": number, "task_goal": "",
                    "task_publish": False, "task_edit": False, "action": "", "action_value": "", "task_op": "",
                    "task_ref": ""})}}], "usage": {}}, 2.0

            with patch.object(agent, "web_available", return_value=True), \
                    patch.object(agent.openrouter, "request_completion", side_effect=router), \
                    patch.object(agent.research, "research", return_value={"status": "abstained", "reason": "x",
                                                                           "answer": "", "sources": [],
                                                                           "timing_ms": {}}) as search:
                agent.turn(str(db), "What about Georgia?", history=history)
        self.assertEqual(search.call_args.args[0], "Who won the 2026 Senate election in Michigan? What about Georgia?")
        self.assertIn("What about Georgia?", seen["clauses"].values())

    def test_a_follow_up_that_names_no_subject_searches_with_the_earlier_question(self):
        import sqlite3
        import tempfile
        from contextlib import closing
        from pathlib import Path

        from me4_voice import agent
        from me4_voice.index import EVIDENCE_SCHEMA

        def bare(prompt, content, name, schema, **kwargs):  # live: 9 of 12 router replies chose the bare clause
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                "route": "web", "answer": "", "document_query": "", "web_clause": 1, "task_goal": "",
                "task_publish": False, "task_edit": False, "action": "", "action_value": "", "task_op": "",
                "task_ref": ""})}}], "usage": {}}, 2.0

        history = [{"user": "What's the latest news on NASA's Artemis II mission?", "swift": "Orion is home.",
                    "status": "answered", "route": "web"}]
        cases = {"And when is the launch planned?": True, "What about 2018?": True, "Is it still on schedule?": True,
                 "Who won the 2022 FIFA World Cup?": False, "And who won the 2022 FIFA World Cup?": False,
                 "When does the Paris marathon start?": False}
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "documents.sqlite"
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute(EVIDENCE_SCHEMA)
            for question, joined in cases.items():
                with self.subTest(question=question), patch.object(agent, "web_available", return_value=True), \
                        patch.object(agent.openrouter, "request_completion", side_effect=bare), \
                        patch.object(agent.research, "research", return_value={
                            "status": "abstained", "reason": "x", "answer": "", "sources": [], "timing_ms": {}}) as search:
                    agent.turn(str(db), question, history=history)
                    expected = f"{history[0]['user']} {question}" if joined else question
                    self.assertEqual(search.call_args.args[0], expected)
            with patch.object(agent, "web_available", return_value=True), \
                    patch.object(agent.openrouter, "request_completion", side_effect=bare), \
                    patch.object(agent.research, "research", return_value={
                        "status": "abstained", "reason": "x", "answer": "", "sources": [], "timing_ms": {}}) as search:
                agent.turn(str(db), "And when is the launch planned?", history=[dict(history[0], route="documents")])
            self.assertEqual(search.call_args.args[0], "And when is the launch planned?",
                             "only a web turn is joined; document text never reaches search")


class CombinedPeriodTests(unittest.TestCase):
    def test_mixed_retry_names_the_rejected_figure_and_accepts_cited_arithmetic(self):
        from me4_voice import grounded

        doc = {"id": "D", "path": "/synthetic/report.md", "locator": "page 1", "text": "The memo counts 43 vans."}
        page = {"id": "W", "url": "https://public.example/fleet", "text": "The bulletin counts 30 vans."}
        base = {"abstain": False, "invalid_premise": False, "images": [],
                "answer": "The local memo counts 43 vans and the bulletin counts 30 vans, a difference of 13.",
                "quotes": [{"id": row["id"], "quote": row["text"]} for row in (doc, page)]}
        rejected = base | {"calculation": ""}
        corrected = base | {"calculation": "43 - 30"}
        replies = [({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(row)}}],
                    "usage": {}}, 1) for row in (rejected, corrected)]
        with patch.object(grounded.openrouter, "request_completion", side_effect=replies) as model, \
                patch("me4_voice.index.source_current", return_value=True), \
                patch.object(research, "names_year", return_value=True), \
                patch.object(research, "citation_dates", return_value={"date": None}):
            result, _, _ = research.synthesize("How do the fleet counts compare?", [page], {}, TODAY, documents=[doc])
        self.assertEqual(result["status"], "answered", result)
        self.assertIn("figures without support were 13", model.call_args.args[0])
        self.assertIn("arithmetic in calculation", model.call_args.args[0])
        self.assertEqual(len(result["sources"]), 2)

    def test_mixed_answers_keep_separate_provenance_and_the_quote_year_rule(self):
        import sqlite3
        import tempfile
        from contextlib import closing
        from pathlib import Path

        from me4_voice import agent
        from me4_voice.index import ingest

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve() / "docs"
            folder.mkdir()
            memo = "Our Senate memo backs Abdul El-Sayed in Michigan."
            (folder / "briefing.md").write_text(f"# Briefing\n\n{memo}\n")
            db = Path(tmp) / "documents.sqlite"
            with closing(sqlite3.connect(db)) as conn:
                ingest(conn, folder)
            page = {"url": "https://recap.example/x", "published_date": "2026-01-15",
                    "raw_content": "Looking back. Elissa Slotkin won the 2024 Senate election in Michigan."}
            current = {"url": "https://ap.example/mi", "published_date": "2026-11-05",
                       "raw_content": "Abdul El-Sayed won the 2026 U.S. Senate election in Michigan."}

            def run(pages, web_quote):
                def selector(_, content, name, schema, **kwargs):
                    self.assertEqual(name, "grounded_answer")
                    evidence = json.loads(content[0]["text"])["evidence"]
                    doc = next(r for r in evidence if r["id"].startswith("E"))
                    web = next(r for r in evidence if r["id"].startswith("W"))
                    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                        "abstain": False, "invalid_premise": False, "images": [], "calculation": "",
                        "answer": f"{memo} {web_quote}", "quotes": [
                            {"id": doc["id"], "quote": memo}, {"id": web["id"], "quote": web_quote}]})}}], "usage": {}}, 5.0
                gathered = {"evidence": research.retain_sources(pages), "search_ms": 1.0, "usage": {}}
                with patch.object(research, "gather", return_value=gathered), \
                        patch.object(agent.openrouter, "request_completion", side_effect=selector):
                    return agent.combined(str(db), None, "Does our memo back the 2026 winner?",
                                          "Senate candidate memo", "Who won the 2026 Senate election in Michigan?")

            wrong = run([page], "Elissa Slotkin won the 2024 Senate election in Michigan.")
            self.assertEqual((wrong["status"], wrong["reason"]), ("abstained", "wrong_period_evidence"))
            right = run([current], "Abdul El-Sayed won the 2026 U.S. Senate election in Michigan.")
        self.assertEqual(right["status"], "answered", right)
        kinds = sorted("url" in source for source in right["sources"])
        self.assertEqual(kinds, [False, True], "one document citation and one web citation, kept apart")
        web = next(source for source in right["sources"] if "url" in source)
        self.assertEqual((web["date"], web["date_basis"]), ("2026-11-05", "published"))
