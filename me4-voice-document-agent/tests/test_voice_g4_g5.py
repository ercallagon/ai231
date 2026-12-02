from datetime import date
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from me4_voice import agent, openrouter, research
from test_research_time import FakeTavily


EXPERIMENTS = Path(__file__).resolve().parents[1] / "experiments"
SPEC = importlib.util.spec_from_file_location("voice_g4_g5", EXPERIMENTS / "voice_g4_g5.py")
experiment = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(experiment)
FIXTURE = json.loads((EXPERIMENTS / "voice_g4_g5_cases.json").read_text())


class ContextualRoutingReplayTests(TestCase):
    def test_followup_dispatches_only_a_verbatim_public_subject(self):
        stable, followup = FIXTURE["routing"][:2]
        question = followup["question"]
        prior = {"user": stable["question"], "swift": followup["previous_answer"],
                 "route": "direct", "status": "answered"}
        for subject, history, expected in (
            ("Canberra", [prior], f"Canberra: {question}"),
            ("Sydney", [prior], None),
            ("", [prior], None),
            ("Canberra", [prior | {"route": "documents"}], question),
        ):
            def respond(prompt, content, name, schema, **options):
                offered = json.loads(content)
                self.assertEqual(offered.get("public_subject_candidate"),
                                 prior["swift"] if history[0]["route"] == "direct" else None)
                reply = {"route": "web", "answer": "", "document_query": "", "web_clause": 1,
                         "web_subject": subject}
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(reply)}}]}, 1

            with self.subTest(subject=subject, prior_route=history[0]["route"]), TemporaryDirectory() as temp, \
                    patch.object(openrouter, "request_completion", side_effect=respond) as router, \
                    patch.object(research, "research", return_value={"status": "answered", "answer": "fixture",
                                 "reason": None, "sources": [], "timing_ms": {}}) as web:
                result = agent.turn(Path(temp) / "empty.sqlite", question, history=history, web=True)
                self.assertEqual(router.call_count, 1)
                if expected:
                    self.assertEqual(result["route"], "web")
                    self.assertEqual((web.call_count, web.call_args.args), (1, (expected,)))  # subject= is optional context
                else:
                    self.assertEqual(result["route"], "clarify")
                    web.assert_not_called()


class LatencyReplayTests(TestCase):
    def test_production_web_selector_uses_the_qualified_effort(self):
        with patch.object(openrouter, "request_completion", return_value=({}, 1)) as model:
            research.complete("A public question", [])
        self.assertEqual(model.call_args.kwargs["effort"], "minimal")

    def test_quote_effort_candidate_preserves_verification_freshness_and_search_fallback(self):
        for effort, selector in (("low", openrouter.complete), ("minimal", experiment.candidate_web_selector)):
            for case in FIXTURE["research"]:
                pages = FIXTURE["pages"]
                tavily = FakeTavily(*([pages[key] for key in batch] for batch in case["batches"]))

                def respond(prompt, content, name, schema, **options):
                    self.assertEqual((name, options["effort"]), ("grounded_quotes", effort))
                    offered = json.loads(content)["evidence"]
                    quote = case["wanted"] if case["wanted"] and any(
                        row["text"] == pages[case["wanted"]]["raw_content"] for row in offered
                    ) else ("old" if case["wanted"] and offered[0]["text"] == pages["old"]["raw_content"] else None)
                    found = next((row for row in offered if quote and row["text"] == pages[quote]["raw_content"]), None)
                    reply = {"abstain": found is None, "quotes": [{"id": found["id"], "quote": found["text"]}] if found else []}
                    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(reply)}}]}, 30

                with self.subTest(effort=effort, case=case["id"]), patch.object(research, "search", tavily), \
                        patch.object(research, "complete", selector), patch.object(openrouter, "request_completion", respond):
                    result = research.research(case["question"], today=date(2026, 11, 29))
                    if case["wanted"]:
                        # 8f4ffc7 (1.3.11): a time-sensitive question's first fallback search starts alongside the
                        # first one and is spent even when the first page already answers (C06-fresh-first).
                        need = research.period(case["question"], date(2026, 11, 29))
                        overlapped = 2 if need["recent"] or need["window_days"] else 1
                        self.assertEqual(len(tavily.plans), max(case["searches"], overlapped))
                        source = result["sources"][0]
                        self.assertEqual((source["url"], source["quote"], source["date"]),
                                         tuple(pages[case["wanted"]][k] for k in ("url", "raw_content", "published_date")))
                    else:
                        self.assertEqual((result["status"], result["sources"]), ("abstained", []))
