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
        reply = self.responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return {"results": reply, "usage": {"credits": 1}}, 12.0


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
        self.assertEqual(research.period("What's the latest Artemis update?", TODAY), {"max_age_days": 45, "years": []})
        self.assertEqual(research.period("Who won the 2026 Senate election in Michigan?", TODAY),
                         {"max_age_days": None, "years": [2026]})
        self.assertEqual(research.period("What happened in the markets today?", TODAY)["max_age_days"], 3)
        self.assertEqual(research.period("Explain photosynthesis", TODAY), {"max_age_days": None, "years": []})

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
        self.assertEqual(result["reason"], "no_source_text")
        self.assertEqual([a["outcome"] for a in result["attempts"]], ["wrong_period_evidence", "no_source_text"])

    def test_latest_questions_skip_stale_pages_without_a_model_call_then_use_dated_news(self):
        tavily = FakeTavily([ARTEMIS_OLD], [ARTEMIS_NEW])
        model = model_quoting(r"Artemis")
        result = self.run_research("What's the latest NASA Artemis update?", tavily, model)
        self.assertEqual((result["status"], result["as_of"]), ("answered", "2026-11-18"))
        self.assertEqual(tavily.plans, [{}, {"topic": "news", "time_range": "month"}])
        self.assertEqual(len(model.calls), 1, "no model tokens spent on stale-only evidence")
        self.assertIn("Source dates by evidence ID", model.calls[0]["question"])

    def test_stale_evidence_is_never_called_current(self):
        result = self.run_research("What's the latest NASA Artemis update?", FakeTavily([ARTEMIS_OLD], [ARTEMIS_OLD]),
                                   model_quoting(r"Artemis"))
        self.assertEqual(result["reason"], "stale_evidence")
        self.assertEqual(result["answer"], "I only found older sources; the newest is from 2 March 2025, "
                                           "so I can't confirm the current answer.")
        self.assertEqual(result["provider_requests"], {"tavily": 2, "openrouter": 0})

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
        self.assertEqual((result["reason"], result["provider_requests"]), ("unsupported_quote", {"tavily": 2, "openrouter": 2}))
        result = self.run_research("Who won the 2026 Senate election in Michigan?", FakeTavily([ELECTION_2026], [ELECTION_2026]),
                                   model_quoting(r"^$"))
        self.assertEqual(result["reason"], "insufficient_evidence")
        self.assertLessEqual(len(result["attempts"]), 2)

    def test_dates_from_feeds_and_page_text(self):
        rows = research.dated([{"id": "W1", "url": "u", "text": "Updated 3 November 2026 and 1 January 2030.",
                                "published_date": None},
                               {"id": "W2", "url": "u", "text": "no dates", "published_date": "Tue, 18 Nov 2026 10:00:00 GMT"}],
                              TODAY)
        self.assertEqual([(r["date"], r["date_basis"]) for r in rows],
                         [("2026-11-03", "mentioned"), ("2026-11-18", "published")], "future dates are ignored")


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
