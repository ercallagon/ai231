"""Experiment I (live): original page images in gold mode for visual-content questions.

The adapter attaches a gold page's original image only when the question names something visual or the page's
markdown is nearly empty. On held-out visual-content questions (content_type Image, Infographic or Chart) that is
5 of 152 physics and 0 of 80 energy questions, so the model reads only the markdown of charts and figures.
crb's ADAPTER.md allows gold mode to use `image_path`.

usage: experiment_i.py PACKS_ROOT OUT_JSONL
Arms: `text` (the adapter's gold evidence as committed) and `pixels` (the same evidence plus the original images of
the first IMAGE_PAGES gold pages). Picks, fixed before any answer was seen: the visual-content questions of
ho_physics, ho_pharma and ho_energy whose first two gold pages have a PNG, every (n // 4)-th, four per pack.
Every call is admitted by the shared ledger (ME4_BENCH_LEDGER / ME4_BENCH_BUDGET_USD).
"""
import json
import os
import sys
import time
from pathlib import Path

from me4_voice import bench_adapter, grounded

PACKS = ("ho_physics", "ho_pharma", "ho_energy")
VISUAL = {"Image", "Infographic", "Chart"}
PER_PACK = 4


def picks(root):
    questions = [json.loads(line) for line in (root / "questions.jsonl").open()]
    eligible = [q for q in questions if VISUAL & set(q.get("content_type") or [])
                and all((root / "pages" / f"{p}.png").is_file() for p in q["gold_pages"][:bench_adapter.IMAGE_PAGES])]
    step = max(1, len(eligible) // PER_PACK)
    return eligible[::step][:PER_PACK]


def evidence_for(question, root, pages, arm):
    rows = [(p, (root / "pages" / f"{p}.md").read_text(errors="replace")
             if (root / "pages" / f"{p}.md").is_file() else "", root / "pages" / f"{p}.png") for p in pages]
    evidence = bench_adapter.page_evidence(question, rows, bench_adapter.GOLD_CONTEXT_CHARS)
    if arm == "pixels":
        for page_id, _, image_path in rows[:bench_adapter.IMAGE_PAGES]:
            if f"image:{page_id}" not in evidence.images and (pixels := bench_adapter.page_image(image_path)):
                evidence.images[f"image:{page_id}"] = ({"label": f"original image of page {page_id}"}, pixels)
    return evidence


def main():
    packs, out = Path(sys.argv[1]), Path(sys.argv[2])
    if not (os.getenv("ME4_BENCH_LEDGER") and os.getenv("ME4_BENCH_BUDGET_USD")):
        raise SystemExit("source the budget env first")
    ledger = bench_adapter.Ledger(Path(os.environ["ME4_BENCH_LEDGER"]))
    done = {(r["qid"], r["arm"]) for r in map(json.loads, out.open())} if out.exists() else set()
    with out.open("a") as f:
        for pack in PACKS:
            root = packs / pack
            for q in picks(root):
                for arm in ("text", "pixels"):
                    if (q["qid"], arm) in done:
                        continue
                    if not ledger.allowed():
                        print(json.dumps({"stopped": "budget", "spent": round(ledger.spent, 6)}))
                        return
                    evidence = evidence_for(q["question"], root, q["gold_pages"], arm)
                    started = time.perf_counter()
                    try:
                        result = grounded.answer(q["question"], evidence)
                    except (RuntimeError, ValueError) as error:
                        result = {"status": "error", "answer": "I don't know", "reason": str(error)[:200],
                                  "usage": [], "sources": []}
                    seconds = time.perf_counter() - started
                    ledger.record({"mode": "experiment-i", "arm": arm, "status": result["status"],
                                   "usage": result.get("usage") or []})
                    usage = [u for u in result.get("usage") or [] if isinstance(u, dict)]
                    f.write(json.dumps({
                        "pack": pack, "qid": q["qid"], "qtype": q["qtype"], "content_type": q["content_type"],
                        "arm": arm, "question": q["question"], "gold_answer": q["answer"],
                        "gold_pages": q["gold_pages"], "images": sorted(evidence.images),
                        "answer": result["answer"], "status": result["status"], "reason": result.get("reason"),
                        "cited": [s.get("id") for s in result.get("sources") or []],
                        "rejections": result.get("rejections") or [], "seconds": round(seconds, 2),
                        "calls": len(usage), "cost": round(sum(float(u.get("cost") or 0) for u in usage), 8),
                        "prompt_tokens": sum(u.get("prompt_tokens") or 0 for u in usage),
                        "completion_tokens": sum(u.get("completion_tokens") or 0 for u in usage)}) + "\n")
                    f.flush()


if __name__ == "__main__":
    main()
