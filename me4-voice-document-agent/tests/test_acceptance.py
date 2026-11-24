"""The frozen acceptance cases through the complete coordinator, with frozen router replies and provider doubles.

This is mock evidence: it proves the integration and the judge, not live model quality. The same cases and judge
run against the real providers with `python -m me4_voice.acceptance --authorized` (capped, paid).
"""

import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

try:
    from me4_voice import acceptance, agent
except ImportError:  # voice requirements (aiohttp) not installed
    acceptance = None


def completion(value):
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}],
            "usage": {"total_tokens": 100, "cost": 0.0001}}, 5.0


class Frozen:
    """What a correct router and selector return for each case; pages come from the case."""

    def __init__(self):
        self.recorder = None

    def request_completion(self, prompt, content, name, schema, **kwargs):
        case, body = self.recorder.case, json.loads(content)
        if name == "swift_route":
            reply = acceptance.DEFAULTS | case["router"]
            if reply["route"] in ("web", "combined"):
                words, excluded = case["expect"]["clause"], case["expect"].get("clause_excludes", [])
                reply["web_clause"] = next(
                    int(k) for k, v in body["web_clauses"].items()
                    if (reply["route"] != "combined" or k != "1") and all(w.casefold() in v.casefold() for w in words)
                    and not any(re.search(rf"\b{re.escape(e)}\b", v, re.I) for e in excluded))
            return completion(reply)
        if name == "grounded_quotes":
            quotes = []
            for pattern in case["quotes"]:
                quotes += [next({"id": row["id"], "quote": sentence} for row in body["evidence"]
                                if row["id"] not in {q["id"] for q in quotes}
                                for sentence in re.split(r"(?<=\.)\s+", " ".join(row["text"].split()))
                                if re.search(pattern, sentence))]
            return completion({"abstain": False, "quotes": quotes})
        if name == "table_query":
            return completion(case["plan"] | {"table": body["tables"][0]["id"]})
        raise AssertionError(f"unexpected model call {name}")

    def search(self, question, domains=(), **plan):
        return {"results": self.recorder.case["pages"], "usage": {"credits": 1}}, 3.0


@unittest.skipIf(acceptance is None, "voice requirements not installed")
class AcceptanceTests(unittest.TestCase):
    def run_cases(self, cases):
        frozen = Frozen()
        recorder = acceptance.Recorder(frozen.request_completion, frozen.search)
        frozen.recorder = recorder
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            stack.enter_context(patch.object(agent, "web_available", return_value=True))
            records = asyncio.run(acceptance.run_cases(cases, Path(tmp), recorder, stack))
        return {r["id"]: r for r in records}, recorder

    def test_every_case_passes_through_the_complete_coordinator(self):
        records, recorder = self.run_cases(acceptance.CASES)
        failures = {k: r["problems"] for k, r in records.items() if not r["passed"]}
        self.assertEqual(failures, {})
        self.assertEqual(len(records), len(acceptance.CASES))
        requests = {k: (r["model_requests"], r["searches"]) for k, r in records.items()}
        self.assertEqual(requests, {"direct": (1, 0), "document": (2, 0), "fresh_web": (2, 1), "follow_up": (2, 1),
                                    "mixed": (2, 1), "calculation": (2, 0), "task_status": (1, 0),
                                    "repo_edit": (1, 0), "never_mind": (1, 0)},
                         "the bounded request budget the live run should also show")
        self.assertIn("published 18 November 2026", records["fresh_web"]["spoken"])
        self.assertIn("65.75", records["calculation"]["answer"])

    def test_the_judge_rejects_wrong_routes_partial_citations_and_unsafe_clauses(self):
        frozen = Frozen()
        wrong = [dict(case) for case in acceptance.CASES if case["id"] in {"mixed", "task_status", "never_mind"}]
        wrong[0]["router"] = wrong[0]["router"] | {"route": "web"}  # misses the documents
        wrong[1]["router"] = {"route": "task_status", "task_op": "cancel", "task_ref": "tide clock"}
        wrong[2]["router"] = {"route": "task_status", "task_op": "cancel", "task_ref": ""}
        recorder = acceptance.Recorder(frozen.request_completion, frozen.search)
        frozen.recorder = recorder
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            stack.enter_context(patch.object(agent, "web_available", return_value=True))
            records = asyncio.run(acceptance.run_cases(wrong, Path(tmp), recorder, stack))
        self.assertTrue(all(not r["passed"] for r in records), [(r["id"], r["passed"], r["problems"]) for r in records])
        self.assertTrue(any(p.startswith("route ") for p in records[0]["problems"]), "web with a document query is "
                        "rejected by the router validator, so the turn is not the expected combined answer")
        self.assertTrue(any("task_op='cancel'" in p for p in records[1]["problems"]))
        self.assertTrue(any("cancelled" in p or "task_op" in p for p in records[2]["problems"]))

    def test_caps_stop_the_run_before_the_next_paid_request(self):
        frozen = Frozen()
        recorder = acceptance.Recorder(frozen.request_completion, frozen.search, {"model_requests": 3})
        frozen.recorder = recorder
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            stack.enter_context(patch.object(agent, "web_available", return_value=True))
            records = asyncio.run(acceptance.run_cases(acceptance.CASES, Path(tmp), recorder, stack))
        self.assertEqual(recorder.calls, 3)
        self.assertEqual(records[-1]["problems"], ["model request cap reached"])
        self.assertLess(len(records), len(acceptance.CASES), "no case is asked after the cap")

    def test_live_runner_refuses_without_authorization(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(acceptance.openrouter, "request_completion", side_effect=AssertionError("paid call")):
            self.assertEqual(acceptance.main(["--out", str(Path(tmp) / "r.json")]), 2)
