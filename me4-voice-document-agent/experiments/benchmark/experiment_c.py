"""Experiment C (live): e2e answers with 5 vs 8 evidence pages on fresh held-out picks, paired, arm order alternating.

usage: experiment_c.py STATE TESSDATA BGE PACKS_ROOT OUT_JSONL
Picks (fixed before any answer was seen): pharma 1, 6, ... 36 and finance 1, 6, 11 (every fifth question after the
regression picks), plus the first two extractive/boolean/numerical pharma questions after index 36 (38, 41) and the
first after finance 16 (17). Replies are recorded when ME4_BENCH_REPLIES is set; every call is ledger-admitted.
"""
import json
import os
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from experiment_a import ledger_lines, post_sse  # noqa: E402

from me4_voice import bench_adapter  # noqa: E402

PICKS = {"ho_pharma": (1, 6, 11, 16, 21, 26, 31, 36, 38, 41), "ho_finance": (1, 6, 11, 17)}


def main():
    state, tess, bge, packs, out = (Path(a) for a in sys.argv[1:6])
    if not (os.getenv("ME4_BENCH_LEDGER") and os.getenv("ME4_BENCH_BUDGET_USD")):
        raise SystemExit("source the budget env first")
    adapter = bench_adapter.Adapter(state.resolve(), tess, bge)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bench_adapter.handler(adapter))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port, n = server.server_address[1], 0
    with out.open("a") as f:
        for pack, picks in PICKS.items():
            questions = [json.loads(line) for line in (packs / pack / "questions.jsonl").open()]
            for q in (questions[i] for i in picks):
                arms = (5, 8) if n % 2 == 0 else (8, 5)
                n += 1
                for pages in arms:
                    if not adapter.ledger.allowed():
                        print(json.dumps({"stopped": "budget", "spent": round(adapter.ledger.spent, 6)}))
                        return
                    bench_adapter.E2E_PAGES = pages
                    before, lines = adapter.ledger.spent, len(ledger_lines())
                    answer, done, first, total = post_sse(port, {"collection": pack, "question": q["question"],
                                                                 "mode": "e2e"})
                    new = ledger_lines()[lines:]
                    entry = json.loads(new[-1]) if new else {}
                    usage = entry.get("usage") or []
                    record = {"pack": pack, "qid": q["qid"], "qtype": q["qtype"], "pages": pages,
                              "question": q["question"], "gold_answer": q["answer"], "gold_pages": q["gold_pages"],
                              "answer": answer, "status": done.get("status"), "reason": done.get("reason"),
                              "cited": done.get("cited"), "first_delta_ms": round(1000 * first) if first else None,
                              "total_ms": round(1000 * total), "cost": round(adapter.ledger.spent - before, 8),
                              "calls": len(usage), "rejections": entry.get("rejections") or [],
                              "prompt_tokens": sum(u.get("prompt_tokens") or 0 for u in usage),
                              "completion_tokens": sum(u.get("completion_tokens") or 0 for u in usage),
                              "reasoning_tokens": sum((u.get("completion_tokens_details") or {}).get(
                                  "reasoning_tokens") or 0 for u in usage)}
                    f.write(json.dumps(record) + "\n")
                    f.flush()
                    print(json.dumps({k: record[k] for k in ("qid", "pages", "status", "calls", "cost", "total_ms",
                                                             "prompt_tokens")}), "|", answer[:110], flush=True)
                    time.sleep(0.2)
    bench_adapter.E2E_PAGES = 5
    server.shutdown()


if __name__ == "__main__":
    main()
