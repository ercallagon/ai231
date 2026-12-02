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
    from me4_voice import acceptance, agent, jobs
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
        case, body = self.recorder.case, json.loads(content if isinstance(content, str) else content[0]["text"])
        if name == "swift_route":
            reply = acceptance.DEFAULTS | case["router"]
            if reply["route"] in ("web", "combined"):
                words, excluded = case["expect"]["clause"], case["expect"].get("clause_excludes", [])
                reply["web_clause"] = next(
                    int(k) for k, v in body["web_clauses"].items()
                    if (reply["route"] != "combined" or k != "1") and all(w.casefold() in v.casefold() for w in words)
                    and not any(re.search(rf"\b{re.escape(e)}\b", v, re.I) for e in excluded))
            return completion(reply)
        if name in ("grounded_quotes", "grounded_answer"):
            quotes = []
            for pattern in case["quotes"]:
                quotes += [next({"id": row["id"], "quote": sentence} for row in body["evidence"]
                                if row["id"] not in {q["id"] for q in quotes}
                                for sentence in re.split(r"(?<=\.)\s+", " ".join(row["text"].split()))
                                if re.search(pattern, sentence))]
            if name == "grounded_answer":
                return completion({"abstain": False, "invalid_premise": False, "quotes": quotes,
                                   "images": [], "calculation": "", "answer": " ".join(q["quote"] for q in quotes)})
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
        # 8f4ffc7 (1.3.11): a time-sensitive web question starts its first fallback search alongside the first
        # search, so "latest" questions spend exactly one more search; mixed is not time-sensitive.
        self.assertEqual(requests, {"direct": (1, 0), "document": (1, 0), "fresh_web": (2, 2), "follow_up": (2, 2),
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
        self.assertEqual([r["passed"] for r in records], [False, False, True],
                         [(r["id"], r["passed"], r["problems"]) for r in records])
        self.assertTrue(any(p.startswith("route ") for p in records[0]["problems"]), "a web route misses the "
                        "documents, so the turn is not the expected combined answer")
        self.assertTrue(any("task_op='cancel'" in p for p in records[1]["problems"]))
        # A wrong cancel for "Never mind" no longer fails the turn: Swift asks first and nothing is stopped.
        self.assertEqual((records[2]["route"], records[2]["reason"]), ("clarify", "confirm_cancel"))
        self.assertTrue(records[2]["answer"].startswith("Should I stop the site task"))

    def test_the_judge_rechecks_claims_against_what_really_happened(self):
        """A reply that looks right but cites a page never retrieved, a quote not in it or not in the index, claims an
        action, or silently changes an existing task fails; the model's account of itself is never trusted."""
        cases = {case["id"]: case for case in acceptance.CASES}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db, jobs_db = acceptance.setup(root)
            before = acceptance.snapshot(jobs_db)
            page = cases["fresh_web"]["pages"][0]
            quote = next(s for s in re.split(r"(?<=\.)\s+", page["raw_content"]) if len(s) > 20)
            evidence = {"pages": {page["url"]: page}, "db": db, "corpus": (root / "docs").resolve(),
                        "today": "2026-11-24"}
            web = {"route": "web", "status": "answered", "answer": quote, "reason": None,
                   "sources": [{"url": page["url"], "quote": quote, "date": page.get("published_date", "")[:10]}]}
            manual = root / "docs" / "pump-manual.md"
            text = "Wear nitrile gloves when servicing the pump."
            doc = {"route": "documents", "status": "answered", "answer": text, "reason": None,
                   "sources": [{"path": str(manual), "locator": "x", "quote": text}]}

            def problems(case, result, before=before):
                return acceptance.judge(cases[case], result, None, None, jobs_db, before, evidence)

            fake_url = web | {"sources": [web["sources"][0] | {"url": "https://example.invalid/made-up"}]}
            self.assertIn("was not returned by the search", " ".join(problems("fresh_web", fake_url)))
            altered = web | {"sources": [web["sources"][0] | {"quote": "Launch was moved to 2031."}]}
            self.assertIn("quote not found in the retrieved text", " ".join(problems("fresh_web", altered)))
            future = web | {"sources": [web["sources"][0] | {"date": "2027-01-01"}]}
            self.assertIn("in the future", " ".join(problems("fresh_web", future)))
            self.assertIn("quote not found in pump-manual.md", " ".join(problems("document", doc)))
            outside = doc | {"sources": [doc["sources"][0] | {"path": "/etc/hostname"}]}
            self.assertIn("is not in the corpus", " ".join(problems("document", outside)))
            claim = {"route": "direct", "status": "answered", "answer": "Done. I've published the site.",
                     "reason": None, "sources": []}
            self.assertIn("claims an action", " ".join(problems("direct", claim)))
            [job_id] = before
            jobs.cancel(jobs_db, job_id)  # the turn said nothing about it, yet the registry changed
            fine = {"route": "direct", "status": "answered", "answer": "I answer from your documents.",
                    "reason": None, "sources": []}
            self.assertIn("an existing task was cancelled or changed", problems("direct", fine))
            # The searched queries are judged, not the router's clause: Swift may join a follow-up with the
            # earlier question, and a private word must never reach any query.
            follow = web | {"sources": []}
            for searched, lacks in ((["And when is the launch planned?"], True),
                                    (["What's the latest news on NASA's Artemis II mission? And when is the launch "
                                      "planned?"], False)):
                evidence["queries"] = searched
                self.assertEqual(any("lacks" in p for p in acceptance.judge(
                    cases["follow_up"], follow, {"web_clause": 1}, {1: "Artemis launch"}, jobs_db,
                    acceptance.snapshot(jobs_db), evidence)), lacks, searched)
            evidence["queries"] = ["What does the IRS mileage rate give?", "our policy mileage rate IRS"]
            self.assertIn("carries private words", " ".join(acceptance.judge(
                cases["mixed"], follow, {"web_clause": 1}, {1: "IRS mileage"}, jobs_db, acceptance.snapshot(jobs_db),
                evidence)))

    def test_a_response_without_usage_stops_the_live_run(self):
        frozen = Frozen()
        recorder = acceptance.Recorder(lambda *a, **k: ({"choices": []}, 1.0), frozen.search, {"cost_usd": 0.3})
        recorder.request_completion("p", "{}", "grounded_quotes", {})
        with self.assertRaises(acceptance.CapReached):
            recorder.request_completion("p", "{}", "grounded_quotes", {})  # nothing more is sent
        self.assertEqual(recorder.stopped, "a response reported no usage, so spend cannot be metered")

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
