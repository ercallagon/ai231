"""Three matched laptop comparisons. Default invocation prints the plan and makes no requests."""

import argparse
from contextlib import closing
from dataclasses import asdict
from datetime import date, datetime
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from me4_voice import agent, openrouter, research, voice_server
from me4_voice.bench_adapter import Ledger
from me4_voice.index import EVIDENCE_SCHEMA, ingest
from scoped_raw import Page, raw_turn
from scoped_workflow import verified_passages
from native_evidence import turn as native_evidence_turn


FIXTURE = Path(__file__).with_name("scoped_raw_cases.json")
RESERVE = 0.006


class BudgetStop(RuntimeError):
    """The request was refused before it reached the transport."""


def compare(cases, as_of, post, *, arms=("incumbent", "challenger")):
    """Every case runs both arms with identical cached web pages and one local index."""
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(as_of.year, as_of.month, as_of.day, 12, tzinfo=tz)

    for case in cases:
        pages = [Page(**row) for row in case["pages"] + case.get("live_supplement", [])]
        with TemporaryDirectory(prefix="swift-raw-compare-") as tmp:
            root = Path(tmp) / "docs"
            root.mkdir()
            for p in pages:
                if p.kind == "documents":
                    (root / Path(p.source).name).write_text(p.text, encoding="utf-8")
            db = Path(tmp) / "evidence.sqlite"
            with closing(sqlite3.connect(db)) as conn, conn:
                if any(root.iterdir()):
                    ingest(conn, root)
                else:
                    conn.execute(EVIDENCE_SCHEMA)

            for arm in arms:
                reads, calls = [], []
                signatures = set()

                def observed_post(body, timeout):
                    signature = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).digest()
                    stage = (body.get("response_format") or {}).get("json_schema", {}).get("name", "agent_tools")
                    call = {"stage": stage, "stage_attempt": 1 + sum(row["stage"] == stage for row in calls),
                            "identical_request_repeated": signature in signatures,
                            "verification_feedback": any("previous selection was rejected" in str(msg.get("content"))
                                                         for msg in body.get("messages", []))}
                    signatures.add(signature)
                    calls.append(call)
                    started = perf_counter()
                    try:
                        result, elapsed = post(body, timeout, case["id"], arm, stage)
                        call.update(usage=result.get("usage"), provider=result.get("provider"), provider_ms=elapsed)
                        return result, elapsed
                    except Exception as error:
                        call.update(error=type(error).__name__, charge_unknown=not isinstance(error, BudgetStop),
                                    admitted=not isinstance(error, BudgetStop))
                        raise
                    finally:
                        call["wall_ms"] = round((perf_counter() - started) * 1000, 3)

                def read(kind, query, domains):
                    started = perf_counter()
                    try:
                        if kind == "documents":
                            return [Page(r["id"], kind, Path(r["path"]).name, r["locator"], r["text"])
                                    for r in verified_passages(db, query)]
                        return [p for p in pages if p.kind == "web"
                                and (not domains or research.domain_match(p.source, domains, secure=True))]
                    finally:
                        reads.append({"kind": kind, "query": query, "domains": list(domains),
                                      "elapsed_ms": round((perf_counter() - started) * 1000, 3)})

                def frozen_gather(query, domains=(), **plan):
                    web = read("web", query, domains)
                    reads[-1]["plan"] = plan
                    return {"evidence": [{"id": p.id, "url": p.source, "text": p.text,
                                          "published_date": p.published_date} for p in web],
                            "search_ms": reads[-1]["elapsed_ms"], "usage": {"credits": 0}}

                with (patch.object(research, "gather", side_effect=frozen_gather),
                      patch.object(research, "search", side_effect=AssertionError("external search is disabled")),
                      patch.object(agent, "web_available", return_value=True),
                      patch.object(research, "datetime", FrozenDateTime),
                      patch.object(agent, "datetime", FrozenDateTime),
                      patch.object(openrouter, "post", side_effect=observed_post),
                      patch.object(openrouter, "stream_completion", side_effect=AssertionError("unmetered stream"))):
                    started = perf_counter()
                    try:
                        if arm == "incumbent":
                            reply = agent.turn(db, case["question"], history=case["history"], web=True)
                            answer = {"status": reply["status"], "route": reply["route"], "reason": reply.get("reason"),
                                      "answer": reply["answer"], "speech": voice_server.spoken(reply),
                                      "citations": reply["sources"], "timings": reply.get("timings"),
                                      "tools": reply.get("tools")}
                        elif arm == "challenger":
                            trace = {}
                            reply = raw_turn(case["question"], case["history"], read, openrouter.request_completion,
                                             today=as_of, domains_by_issuer={"iea": ("iea.org",),
                                                                             "international energy agency":
                                                                             ("iea.org",)},
                                             diagnostics=trace)
                            answer = {"status": reply.status, "speech": reply.speech, "stages": reply.stages,
                                      "citations": [{k: v for k, v in asdict(c).items() if k != "original"}
                                                    for c in reply.citations], "diagnostics": trace}
                        else:
                            def local_read(query):
                                return [{"id": r["id"], "source": Path(r["path"]).name,
                                         "locator": r["locator"], "text": r["text"]}
                                        for r in verified_passages(db, query)]

                            def public_read(query, domains):
                                matching = read("web", query, domains)
                                period = research.period(query, as_of)
                                result = []
                                for page in matching:
                                    row = {"id": page.id, "url": page.source, "text": page.text,
                                           "published_date": page.published_date}
                                    dated = research.dated([row], as_of)
                                    if not dated or (research.in_window(dated[0], period, as_of)
                                                     and research.names_year(dated[0], period)):
                                        result.append({"id": page.id, "source": page.source,
                                                       "locator": page.locator, "text": page.text})
                                return result

                            # The cached mixed fixture supplies an already authorized source scope.
                            domains = ("iea.org",) if case["id"] == "mixed" else ()
                            clause = "when was the IEA founded?" if domains else None
                            trace = {}
                            reply = native_evidence_turn(case["question"], local_read, public_read,
                                                         openrouter.request_tools, openrouter.request_completion,
                                                         today=as_of, domains=domains, public_clause=clause,
                                                         trace=trace)
                            answer = {"status": reply["status"], "claims": reply["claims"],
                                      "latency_ms": reply["latency_ms"], "trace": trace}
                    except RuntimeError as error:
                        if not any("error" in call for call in calls):
                            raise
                        answer = {"status": "error", "error": type(error).__name__}
                yield {"case": case["id"], "arm": arm, "elapsed_ms": round((perf_counter() - started) * 1000, 3),
                       "model_calls": calls, "read_calls": reads, "tavily_credits": 0,
                       "billed_openrouter_usd_reported": sum((call.get("usage") or {}).get("cost", 0) for call in calls),
                       "judge": case["judge"]} | answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-paid", action="store_true")
    parser.add_argument("--run-budget-usd", type=float)
    parser.add_argument("--case", choices=("news", "entity", "mixed", "heldout"))
    parser.add_argument("--arm", choices=("incumbent", "challenger", "native"))
    args = parser.parse_args()
    fixture = json.loads(FIXTURE.read_text())
    cases = [c for c in fixture["cases"] if not args.case or args.case == c["id"]]
    arms = (args.arm,) if args.arm else ("incumbent", "challenger")
    if not args.execute_paid:
        print(json.dumps({"mode": "plan_only", "arms": arms,
                          "as_of": fixture["as_of"], "paid_searches": 0,
                          "cases": [{"id": c["id"], "question": c["question"], "judge": c["judge"]}
                                    for c in cases]}, indent=2))
        return
    if args.run_budget_usd is None or not math.isfinite(args.run_budget_usd) or args.run_budget_usd < RESERVE:
        parser.error("--execute-paid requires an explicitly approved --run-budget-usd")
    if not all(os.getenv(name) for name in ("ME4_BENCH_LEDGER", "ME4_BENCH_BUDGET_USD")):
        parser.error("the existing shared ledger and cumulative ceiling are required")
    ledger = Ledger(Path(os.environ["ME4_BENCH_LEDGER"]))
    starting = ledger.spent
    cumulative = float(os.environ["ME4_BENCH_BUDGET_USD"])
    if not math.isfinite(cumulative):
        parser.error("the shared cumulative ceiling must be finite")
    ceiling = min(cumulative, starting + args.run_budget_usd)
    transport = openrouter.post
    stopped = False

    def paid(body, timeout, case, arm, stage):
        nonlocal stopped
        if stopped or ledger.spent + RESERVE > ceiling:
            stopped = True
            raise BudgetStop("Approved comparison budget reached")
        try:
            result, elapsed = transport(body, timeout)
        except Exception as error:
            stopped = True
            ledger.record({"case": case, "arm": arm, "stage": stage, "usage": [],
                           "charge_unknown": True, "error": type(error).__name__})
            raise
        usage = result.get("usage") or {}
        ledger.record({"case": case, "arm": arm, "stage": stage, "usage": [usage], "elapsed_ms": elapsed})
        if not isinstance(usage.get("cost"), (int, float)):
            stopped = True
            raise RuntimeError("Unmetered provider response. Comparison stopped.")
        return result, elapsed

    for result in compare(cases, date.fromisoformat(fixture["as_of"]), paid, arms=arms):
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if stopped:
            raise SystemExit("Comparison halted before another arm. Inspect the partial log and ledger.")


if __name__ == "__main__":
    main()
