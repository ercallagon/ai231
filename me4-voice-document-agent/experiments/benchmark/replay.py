"""Offline re-verification of recorded model replies (ME4_BENCH_REPLIES) with the grounded checks under PYTHONPATH.
No model calls. usage: replay.py REPLIES_JSONL PACKS_ROOT
e2e and gold records are rebuilt from the pack's page files in the recorded order; web records are skipped.
"""
import json
import sys
from pathlib import Path

from me4_voice import bench_adapter, grounded


def verdict(question, evidence, reply):
    if reply is None:
        return "invalid_model_response"
    result, reason, _ = grounded.check(reply, evidence, question)
    if result is None:
        return reason
    if result["status"] == "invalid_premise":
        return "invalid_premise"
    text = grounded.normalized(reply.get("answer") or "")
    if not 1 <= len(text) <= grounded.MAX_ANSWER:
        return "invalid_model_response"
    if not grounded.figures_supported(text, result):
        return "unsupported_figure"
    if hasattr(grounded, "dropped_bounds") and grounded.dropped_bounds(
            text, [s["quote"] for s in result["sources"] if "quote" in s]):
        return "dropped_qualifier"
    if hasattr(grounded, "paired_series") and not result["pixels"] and grounded.paired_series(
            text, [s["quote"] for s in result["sources"] if "quote" in s]):
        return "unaligned_series"
    return "answered"


def main():
    replies, packs = Path(sys.argv[1]), Path(sys.argv[2])
    changed = total = 0
    for line in replies.open():
        record = json.loads(line)
        if record["mode"] == "web":
            continue
        folder = packs / record["collection"] / "pages"
        pages = [(page, (folder / f"{page}.md").read_text(errors="replace") if (folder / f"{page}.md").is_file()
                  else "", folder / f"{page}.png") for page in dict.fromkeys(record["passages"] + [image.removeprefix("image:") for image in record["images"]])]
        evidence = bench_adapter.page_evidence(record["question"], pages)
        now = [verdict(record["question"], evidence, reply) for reply in record["replies"]]
        final = next((v for v in now if v in ("answered", "invalid_premise")), now[-1] if now else "none")
        total += 1
        outcome = final if final in ("answered", "invalid_premise") else "abstained"
        changed += outcome != record["status"]
        print(f"{record['status']:>15} -> {final:<22} {now} | {record['question'][:70]}")
    print(f"{changed} of {total} records change outcome under the current checks")


if __name__ == "__main__":
    main()
