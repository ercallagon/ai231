"""Experiment A (live): the round-1 picks (indices 0, 5, 10, 15, 20, 25 of ho_pharma and ho_finance) through the
adapter's real HTTP /answer SSE path, so first-delta time and total time are measured on the wire.

usage: experiment_a.py STATE TESSDATA BGE PACKS_ROOT OUT_JSONL [--mode e2e|gold] [--qids a,b]
Every call is admitted by the shared ledger (ME4_BENCH_LEDGER / ME4_BENCH_BUDGET_USD); replies are recorded when
ME4_BENCH_REPLIES is set. --mode gold sends the question's gold pages as context (the benchmark's gold mode).
"""
import http.client
import json
import os
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

from me4_voice import bench_adapter

PICK = (0, 5, 10, 15, 20, 25)
PACKS = ("ho_pharma", "ho_finance")


def ledger_lines():
    path = Path(os.environ["ME4_BENCH_LEDGER"])
    return path.read_text().splitlines() if path.is_file() else []


def post_sse(port, body):
    data = json.dumps(body).encode()
    started = time.perf_counter()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    conn.request("POST", "/answer", data, {"Content-Type": "application/json", "Content-Length": str(len(data))})
    response = conn.getresponse()
    first = None
    events = []
    for raw in response:
        line = raw.decode().strip()
        if not line.startswith("data:"):
            continue
        event = json.loads(line[5:])
        if "delta" in event and first is None:
            first = time.perf_counter() - started
        events.append(event)
    total = time.perf_counter() - started
    conn.close()
    answer = "".join(e.get("delta", "") for e in events)
    done = next((e for e in events if e.get("done")), {})
    return answer, done, first, total


def main():
    state, tess, bge, packs, out = (Path(a) for a in sys.argv[1:6])
    mode = sys.argv[sys.argv.index("--mode") + 1] if "--mode" in sys.argv else "e2e"
    wanted = set(sys.argv[sys.argv.index("--qids") + 1].split(",")) if "--qids" in sys.argv else None
    if not (os.getenv("ME4_BENCH_LEDGER") and os.getenv("ME4_BENCH_BUDGET_USD")):
        raise SystemExit("source the budget env first: every call counts against one ceiling")
    adapter = bench_adapter.Adapter(state.resolve(), tess, bge)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bench_adapter.handler(adapter))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    with out.open("a") as f:
        for pack in PACKS:
            questions = [json.loads(line) for line in (packs / pack / "questions.jsonl").open()]
            entry = adapter.collections.get(pack)
            for q in (questions[i] for i in PICK):
                if wanted and q["qid"] not in wanted:
                    continue
                if not adapter.ledger.allowed():
                    print(json.dumps({"stopped": "budget", "spent": round(adapter.ledger.spent, 6)}))
                    return
                body = {"collection": pack, "question": q["question"], "mode": mode}
                if mode == "gold":
                    folder = packs / pack / "pages"
                    body["context"] = [{"page_id": p, "markdown": (folder / f"{p}.md").read_text(errors="replace"),
                                        "image_path": str(folder / f"{p}.png")} for p in q["gold_pages"]]
                ranked = bench_adapter.ranked_pages(entry, q["question"], bge, bench_adapter.E2E_PAGES)
                before, lines = adapter.ledger.spent, len(ledger_lines())
                answer, done, first, total = post_sse(port, body)
                after = adapter.ledger.spent
                new = ledger_lines()[lines:]
                ledger = json.loads(new[-1]) if new else {}
                record = {"pack": pack, "qid": q["qid"], "qtype": q["qtype"], "content_type": q["content_type"],
                          "mode": mode, "question": q["question"], "gold_answer": q["answer"],
                          "gold_pages": q["gold_pages"], "ranked": ranked,
                          "gold_ranked": [p for p in ranked if p in q["gold_pages"]],
                          "answer": answer, "status": done.get("status"), "reason": done.get("reason"),
                          "cited": done.get("cited"), "first_delta_ms": round(1000 * first) if first else None,
                          "total_ms": round(1000 * total), "cost": round(after - before, 8),
                          "calls": len(ledger.get("usage") or []), "rejections": ledger.get("rejections") or [],
                          "run": os.getenv("ANSWER_RUN", "exp-a")}
                f.write(json.dumps(record) + "\n")
                f.flush()
                print(json.dumps({k: record[k] for k in ("qid", "status", "calls", "cost", "first_delta_ms",
                                                         "total_ms", "answer")})[:320], flush=True)
    server.shutdown()


if __name__ == "__main__":
    main()
