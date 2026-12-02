"""Experiment G (live): answer policy on gold pages, the benchmark's generator-only layer.

ViDoRe gold and e2e score only "Correct" (partial and missing both score 0), unlike CRAG, which penalises a wrong
answer. This measures whether Swift's short, strictly verified answers forfeit that accuracy.

usage: experiment_g.py PACKS_ROOT OUT_JSONL ARM [ARM ...]    ARM = style:model[:guided][:e2e], e.g. short:google/gemini-3.1-flash-lite
e2e ranks the pages with the adapter over the held-out indexes (ME4_G_STATE, ME4_G_BGE) and uses the e2e picks
8, 18, 28, ... instead of the gold pages.
Picks, fixed before any answer was seen: indices 3, 13, 23, ... of ho_pharma and ho_finance (never used by an earlier
round), the first 15 of each. Every call is admitted by the shared ledger (ME4_BENCH_LEDGER / ME4_BENCH_BUDGET_USD).
Each record keeps the verified result and the last parsed draft, so a best-effort policy (return the draft when only
verification failed) is scored from the same calls.
"""
import json
import os
import sys
import time
from pathlib import Path

from me4_voice import bench_adapter, grounded, openrouter

PACKS = ("ho_pharma", "ho_finance")
PICKS = tuple(range(3, 400, 10))[:15]
if os.getenv("ME4_G_OFFSET"):  # a fresh validation set: the same stride, shifted (ME4_G_OFFSET=3 -> 6, 16, ...)
    PICKS = tuple(i + int(os.environ["ME4_G_OFFSET"]) for i in PICKS)
GUIDANCE = ("These pages were selected because they answer the question. Answer from them; set abstain=true only if "
            "they are unrelated to the question.")


def main():
    packs, out, arms = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
    if not (os.getenv("ME4_BENCH_LEDGER") and os.getenv("ME4_BENCH_BUDGET_USD")):
        raise SystemExit("source the budget env first")
    ledger = bench_adapter.Ledger(Path(os.environ["ME4_BENCH_LEDGER"]))
    done = {(r["qid"], r["arm"]) for r in map(json.loads, out.open())} if out.exists() else set()
    with out.open("a") as f:
        for pack in PACKS:
            root = packs / pack
            questions = [json.loads(line) for line in (root / "questions.jsonl").open()]
            e2e = any(arm.endswith(":e2e") for arm in arms)
            picks = tuple(i + 5 for i in PICKS) if e2e else PICKS
            if e2e:
                entry = json.loads((Path(os.environ["ME4_G_STATE"]) / "collections.json").read_text())[pack]
            for q in (questions[i] for i in picks if i < len(questions)):
                ranked = (bench_adapter.ranked_pages(entry, q["question"], Path(os.environ["ME4_G_BGE"]),
                                                     bench_adapter.E2E_PAGES) if e2e else q["gold_pages"])
                pages = [(p, (root / "pages" / f"{p}.md").read_text(errors="replace")
                          if (root / "pages" / f"{p}.md").is_file() else "", root / "pages" / f"{p}.png")
                         for p in ranked]
                evidence = bench_adapter.page_evidence(q["question"], pages)
                for arm in arms:
                    if (q["qid"], arm) in done:
                        continue
                    if not ledger.allowed():
                        print(json.dumps({"stopped": "budget", "spent": round(ledger.spent, 6)}))
                        return
                    style, model, *flags = arm.split(":")
                    openrouter.MODEL = model
                    started = time.perf_counter()
                    try:
                        result = grounded.answer(q["question"], evidence, style=style,
                                                 guidance=GUIDANCE if "guided" in flags else "")
                    except (RuntimeError, ValueError) as error:
                        result = {"status": "error", "answer": "I don't know", "reason": str(error)[:200],
                                  "usage": [], "replies": []}
                    seconds = time.perf_counter() - started
                    ledger.record({"mode": "experiment-g", "arm": arm, "status": result["status"],
                                   "usage": result.get("usage") or []})
                    drafts = [r.get("answer") for r in result.get("replies") or []
                              if isinstance(r, dict) and not r.get("abstain") and r.get("answer")]
                    usage = [u for u in result.get("usage") or [] if isinstance(u, dict)]
                    f.write(json.dumps({
                        "pack": pack, "qid": q["qid"], "qtype": q["qtype"], "content_type": q["content_type"],
                        "arm": arm, "question": q["question"], "gold_answer": q["answer"],
                        "gold_pages": q["gold_pages"], "pages": ranked, "answer": result["answer"], "status": result["status"],
                        "reason": result.get("reason"), "draft": drafts[-1] if drafts else None,
                        "replies": result.get("replies") or [], "rejections": result.get("rejections") or [],
                        "seconds": round(seconds, 2), "calls": len(usage),
                        "cost": round(sum(float(u.get("cost") or 0) for u in usage), 8),
                        "prompt_tokens": sum(u.get("prompt_tokens") or 0 for u in usage),
                        "completion_tokens": sum(u.get("completion_tokens") or 0 for u in usage)}) + "\n")
                    f.flush()


if __name__ == "__main__":
    main()
