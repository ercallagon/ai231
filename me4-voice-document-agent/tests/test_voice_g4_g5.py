from datetime import date
import importlib.util
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from me4_voice import openrouter, research
from test_research_time import FakeTavily


EXPERIMENTS = Path(__file__).resolve().parents[1] / "experiments"
SPEC = importlib.util.spec_from_file_location("voice_g4_g5", EXPERIMENTS / "voice_g4_g5.py")
experiment = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(experiment)
FIXTURE = json.loads((EXPERIMENTS / "voice_g4_g5_cases.json").read_text())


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
                        self.assertEqual(len(tavily.plans), case["searches"])
                        source = result["sources"][0]
                        self.assertEqual((source["url"], source["quote"], source["date"]),
                                         tuple(pages[case["wanted"]][k] for k in ("url", "raw_content", "published_date")))
                    else:
                        self.assertEqual((result["status"], result["sources"]), ("abstained", []))
