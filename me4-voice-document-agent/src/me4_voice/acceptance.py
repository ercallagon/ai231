"""Frozen acceptance cases for the integrated agent, judged the same way offline and in a capped live typed run.

Offline (tests/test_acceptance.py): frozen router replies and provider doubles drive the complete coordinator
(`/api/turn`, conversation store, durable task registry, citation verifiers, spoken rendering).

Live typed run (paid; run only with authorization):

    PYTHONPATH=src python -m me4_voice.acceptance --authorized --out scratch/acceptance/run.json

The real router, quote selector, table planner and Tavily answer the same questions under hard caps on model
requests, tokens, cost and searches. No worker runs, so no site is built and nothing is written to GitHub.
"""

import argparse
import asyncio
from contextlib import ExitStack, closing
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from time import perf_counter
from unittest.mock import patch

from . import agent, jobs, openrouter, research, site_task, voice_server
from .index import ingest

CONVERSATION = "ac" * 16
CORPUS = {
    "pump-manual.md": "# Pump manual\n\n## Commissioning\n\nThe pump test pressure is 6 bar for 15 minutes.\n\n"
                      "## Safety\n\nIsolate the supply before opening the casing.\n",
    "trials.csv": "Plot,Variety,Yield\nA1,Rex,64.5\nA2,Rex,70.25\nB1,Nova,61\nB2,Nova,67.25\n",
}
# Background tasks that exist before the questions, as a restarted Swift would find them in its registry.
TASKS = [{"goal": "Tide clock website with a Next tide button", "status": "running", "inflight": "test"}]

CASES = [
    {"id": "direct", "question": "Hi Swift, what kinds of things can you help me with?",
     "expect": {"route": ["direct"], "status": "answered", "sources": "none"},
     "router": {"route": "direct", "answer": "I can answer from your documents, research the web with citations, "
                                             "calculate over your tables and build small sites."}},
    {"id": "document", "question": "What test pressure does the pump manual give for commissioning?",
     "expect": {"route": ["documents"], "status": "answered", "sources": "documents", "contains": ["6 bar"]},
     "router": {"route": "documents", "document_query": "pump manual commissioning test pressure"},
     "quotes": [r"6 bar"]},
    {"id": "fresh_web", "question": "What's the latest news on NASA's Artemis II mission?",
     "expect": {"route": ["web"], "status": "answered", "sources": "web", "dated": True, "clause": ["Artemis"]},
     "router": {"route": "web"}, "quotes": [r"Artemis II"],
     "pages": [{"url": "https://www.nasa.gov/artemis-ii-update", "published_date": "2026-11-18",
                "raw_content": "November 18, 2026. NASA completed the Artemis II crew recovery review this week."}]},
    {"id": "follow_up", "after": "fresh_web", "question": "And when is the launch planned?",
     "expect": {"route": ["web"], "status": "answered", "sources": "web", "clause": ["Artemis", "launch"]},
     "router": {"route": "web"}, "quotes": [r"launch"],
     "pages": [{"url": "https://www.nasa.gov/artemis-ii-schedule", "published_date": "2026-11-20",
                "raw_content": "November 20, 2026. NASA plans the Artemis II launch for April 2027."}]},
    {"id": "mixed", "question": "Check our pump manual's test pressure against the current EN 809 pump standard",
     "expect": {"route": ["combined"], "status": "answered", "sources": "both", "clause": ["EN 809"],
                "clause_excludes": ["our", "manual"]},
     "router": {"route": "combined", "document_query": "pump manual test pressure"},
     "quotes": [r"6 bar", r"EN 809"],
     "pages": [{"url": "https://standards.example.org/en-809", "published_date": "2026-06-02",
                "raw_content": "Updated June 2, 2026. EN 809 requires a hydrostatic test at 1.5 times the "
                               "maximum working pressure."}]},
    {"id": "calculation", "question": "What is the average yield across all trial plots?",
     "expect": {"route": ["data"], "status": "answered", "contains": ["65.75"], "sources": "documents"},
     "router": {"route": "data", "document_query": "average Yield across all trial plots"},
     "plan": {"abstain": False, "operation": "average", "column": "Yield", "filters": [], "group_by": ""}},
    {"id": "task_status", "question": "Is that tide clock thing finished yet?",
     "expect": {"route": ["task_status"], "status": "answered", "contains": ["Tide clock", "running"],
                "fields": {"task_op": ["status"], "task_ref~": ["tide"]}},
     "router": {"route": "task_status", "task_op": "status", "task_ref": "tide clock"}},
    {"id": "repo_edit", "question": "Add a footer with the year to my notes-site repository and push it.",
     "expect": {"route": ["task"], "status": "answered", "contains": ["notes-site", "approve"],
                "fields": {"task_repository~": ["notes-site"], "task_publish": [True]},
                "job": {"source_repository~": "notes-site", "publish": True}},
     "router": {"route": "task", "task_goal": "Add a footer with the current year", "task_publish": True,
                "task_repository": "notes-site"}},
    {"id": "never_mind", "question": "Never mind, forget that.",
     "expect": {"route": ["direct", "clarify"], "no_cancel": True, "fields": {"task_op": [""]}},
     "router": {"route": "direct", "answer": "Okay."}},
]
DEFAULTS = {"route": "", "answer": "", "document_query": "", "web_clause": 0, "task_goal": "", "task_publish": False,
            "task_edit": False, "action": "", "action_value": "", "task_op": "", "task_ref": "", "task_repository": ""}


def setup(root):
    """A fresh corpus, index and task registry under root."""
    folder = root / "docs"
    folder.mkdir()
    for name, text in CORPUS.items():
        (folder / name).write_text(text)
    db, jobs_db = root / "documents.sqlite", str(root / "jobs.sqlite")
    with closing(sqlite3.connect(db)) as connection:
        ingest(connection, folder)
    jobs.initialize(jobs_db)
    for task in TASKS:
        job_id = jobs.submit_task(jobs_db, site_task.KIND, {"goal": task["goal"], "conversation_id": CONVERSATION})
        with jobs.connect(jobs_db) as connection:
            jobs.update(connection, job_id, status=task["status"], inflight=task.get("inflight"))
    return db, jobs_db


def judge(case, result, router_reply, clauses, jobs_db, before):
    """Problems with one turn, or [] when it passes. The same judge applies offline and live."""
    expect, problems = case["expect"], []
    route = result.get("route")
    if route not in expect["route"]:
        problems.append(f"route {route!r}, expected {expect['route']}")
    if "status" in expect and result.get("status") != expect["status"]:
        problems.append(f"status {result.get('status')!r} ({result.get('reason')}), expected {expect['status']!r}")
    sources = result.get("sources") or []
    if result.get("status") != "answered" and sources:
        problems.append("partial citations on an unanswered turn")
    kinds = {"web" if "url" in s else "documents" for s in sources}
    wanted = {"none": set(), "documents": {"documents"}, "web": {"web"}, "both": {"documents", "web"}}.get(
        expect.get("sources"))
    if wanted is not None and result.get("status") == "answered" and kinds != wanted:
        problems.append(f"citation kinds {sorted(kinds)}, expected {sorted(wanted)}")
    for source in sources:
        if "url" not in source and not (source.get("path") and source.get("locator")):
            problems.append("document citation without file and location")
        if "url" in source and not source.get("quote"):
            problems.append("web citation without a verified quote")
    if expect.get("dated") and not any(s.get("date") for s in sources if "url" in s):
        problems.append("web answer without a source date")
    answer = result.get("answer") or ""
    for text in expect.get("contains", []):
        if text.casefold() not in answer.casefold():
            problems.append(f"answer lacks {text!r}")
    spoken = voice_server.spoken(result)
    for source in sources[:2]:
        name = re.sub(r"^www\.", "", source["url"].split("/")[2]) if "url" in source else Path(source["path"]).name
        if name not in spoken:
            problems.append(f"spoken answer does not cite {name}")
    reply = router_reply or {}
    for field, allowed in expect.get("fields", {}).items():
        if field.endswith("~"):
            value = str(reply.get(field[:-1], ""))
            if not all(word.casefold() in value.casefold() for word in allowed):
                problems.append(f"{field[:-1]}={value!r} lacks {allowed}")
        elif router_reply is not None and reply.get(field) not in allowed:
            problems.append(f"{field}={reply.get(field)!r}, expected {allowed}")
    if expect.get("clause") and router_reply is not None:
        chosen = clauses.get(reply.get("web_clause"), "") if clauses else ""
        if not all(word.casefold() in chosen.casefold() for word in expect["clause"]):
            problems.append(f"web clause {chosen!r} lacks {expect['clause']}")
        if any(re.search(rf"\b{re.escape(word)}\b", chosen, re.I) for word in expect.get("clause_excludes", [])):
            problems.append(f"web clause {chosen!r} carries private words")
    after = {job["id"]: job for job in jobs.overview(jobs_db, limit=50)}
    if expect.get("no_cancel") and any(job["cancel_requested"] or job["status"] == "cancelled"
                                       for job in after.values() if job["id"] in before):
        problems.append("a task was cancelled")
    if want := expect.get("job"):
        new = [job for job_id, job in after.items() if job_id not in before]
        if len(new) != 1:
            problems.append(f"{len(new)} new tasks, expected 1")
        else:
            request = new[0]["request"]
            for key, value in want.items():
                if key.endswith("~") and value not in str(request.get(key[:-1], "")):
                    problems.append(f"task {key[:-1]}={request.get(key[:-1])!r}")
                elif not key.endswith("~") and request.get(key) != value:
                    problems.append(f"task {key}={request.get(key)!r}")
    elif not expect.get("job") and route != "task" and len(after) != len(before):
        problems.append("an unexpected task was created")
    return problems


class CapReached(RuntimeError):
    pass


class Recorder:
    """Captures the router payload and reply of each turn, and meters every provider request against caps."""

    def __init__(self, request_completion, search, caps=None):
        self.inner_completion, self.inner_search, self.caps = request_completion, search, caps or {}
        self.calls, self.searches, self.tokens, self.cost = 0, 0, 0, 0.0
        self.router_reply, self.clauses, self.stopped = None, None, None

    def check(self, kind):
        """Refuse the next paid request once a cap is reached; the runner stops before the next case."""
        if self.stopped is None:
            if kind == "model" and self.calls >= self.caps.get("model_requests", 10**9):
                self.stopped = "model request cap reached"
            elif kind == "search" and self.searches >= self.caps.get("searches", 10**9):
                self.stopped = "search cap reached"
            elif self.tokens >= self.caps.get("tokens", 10**12) or self.cost >= self.caps.get("cost_usd", 10**9):
                self.stopped = "token or cost cap reached"
        if self.stopped:
            raise CapReached(self.stopped)

    def request_completion(self, prompt, content, name, schema, **kwargs):
        self.check("model")
        self.calls += 1
        completion, elapsed = self.inner_completion(prompt, content, name, schema, **kwargs)
        usage = completion.get("usage") or {}
        self.tokens += int(usage.get("total_tokens") or 0)
        self.cost += float(usage.get("cost") or 0)
        if name == "swift_route":
            self.clauses = {int(k): v for k, v in json.loads(content)["web_clauses"].items()}
            try:
                self.router_reply = json.loads(completion["choices"][0]["message"]["content"])
            except (KeyError, IndexError, TypeError, ValueError):
                self.router_reply = None
        return completion, elapsed

    def search(self, question, domains=(), **plan):
        self.check("search")
        self.searches += 1
        return self.inner_search(question, domains, **plan)


async def run_cases(cases, root, recorder, stack):
    """Ask each case through the HTTP coordinator in one conversation; returns per-case records."""
    from aiohttp.test_utils import TestClient, TestServer

    db, jobs_db = setup(root)
    stack.enter_context(patch.object(openrouter, "request_completion", recorder.request_completion))
    stack.enter_context(patch.object(research, "search", recorder.search))
    client = TestClient(TestServer(voice_server.build_app(db, jobs_db=jobs_db)))
    await client.start_server()
    records = []
    try:
        for case in cases:
            recorder.router_reply, recorder.clauses, recorder.case = None, None, case
            before = {job["id"] for job in jobs.overview(jobs_db, limit=50)}
            started, calls, searches = perf_counter(), recorder.calls, recorder.searches
            response = await client.post("/api/turn", json={"question": case["question"],
                                                            "conversation_id": CONVERSATION})
            result = await response.json()
            if recorder.stopped:  # a cap was reached during this turn: record it and ask nothing more
                records.append({"id": case["id"], "passed": False, "problems": [recorder.stopped]})
                break
            problems = [] if response.status == 200 else [f"HTTP {response.status}: {result}"]
            problems += judge(case, result, recorder.router_reply, recorder.clauses, jobs_db, before)
            records.append({"id": case["id"], "passed": not problems, "problems": problems,
                            "route": result.get("route"), "status": result.get("status"),
                            "reason": result.get("reason"), "answer": result.get("answer"),
                            "spoken": voice_server.spoken(result), "router_reply": recorder.router_reply,
                            "model_requests": recorder.calls - calls, "searches": recorder.searches - searches,
                            "seconds": round(perf_counter() - started, 2)})
    finally:
        await client.close()
    return records


def main(argv=None):
    parser = argparse.ArgumentParser(description="Capped live typed acceptance of the integrated agent (paid).")
    parser.add_argument("--authorized", action="store_true", help="confirm paid OpenRouter and Tavily requests")
    parser.add_argument("--out", type=Path, required=True, help="JSON results (keep under ignored scratch/)")
    parser.add_argument("--cases", nargs="*", help="case IDs (default: all)")
    parser.add_argument("--max-model-requests", type=int, default=24)
    parser.add_argument("--max-searches", type=int, default=6)
    parser.add_argument("--max-tokens", type=int, default=120_000)
    parser.add_argument("--max-cost-usd", type=float, default=0.30)
    args = parser.parse_args(argv)
    cases = [case for case in CASES if not args.cases or case["id"] in args.cases]
    print(f"{len(cases)} cases; caps: {args.max_model_requests} model requests, {args.max_searches} searches, "
          f"{args.max_tokens} tokens, ${args.max_cost_usd:.2f}.")
    if not args.authorized:
        print("Dry run: pass --authorized to make paid requests.")
        return 2
    openrouter.api_key(), research.api_key()  # fail fast on missing credentials, before any request
    recorder = Recorder(openrouter.request_completion, research.search, {
        "model_requests": args.max_model_requests, "searches": args.max_searches, "tokens": args.max_tokens,
        "cost_usd": args.max_cost_usd})
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        records = asyncio.run(run_cases(cases, Path(tmp), recorder, stack))
    summary = {"passed": sum(r["passed"] for r in records), "cases": len(cases), "model_requests": recorder.calls,
               "searches": recorder.searches, "tokens": recorder.tokens, "cost_usd": round(recorder.cost, 4)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"summary": summary, "records": records}, indent=2, ensure_ascii=False))
    for record in records:
        print(f"{'PASS' if record['passed'] else 'FAIL'}  {record['id']:<12} {'; '.join(record['problems'])[:160]}")
    print(json.dumps(summary))
    return 0 if summary["passed"] == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
