"""Cross-encoder reranking of Swift's top-30 pages (local, no provider calls), scored with crb's metric.

usage: rerank_test.py PACK_DIR STATE BGE CACHE_DIR MODEL OUT_JSON [--limit N]
"""
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ.get("CRB_ROOT", "../me4-rag-bench"))  # the me4-rag-bench checkout
from crb.score import retrieval  # noqa: E402

from me4_voice import bench_adapter  # noqa: E402

import os
DEPTH, CHARS = int(os.getenv("RERANK_DEPTH", 30)), int(os.getenv("RERANK_CHARS", 2_000))


def main():
    pack, state, bge, cache = (Path(a) for a in sys.argv[1:5])
    name, out = sys.argv[5], Path(sys.argv[6])
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    started = time.monotonic()
    model = TextCrossEncoder(model_name=name, cache_dir=str(cache), threads=2)
    load_s = time.monotonic() - started
    questions = [json.loads(line) for line in (pack / "questions.jsonl").open()][:limit]
    qrels = retrieval.normalize_qrels([json.loads(line) for line in (pack / "qrels.jsonl").open()])
    adapter = bench_adapter.Adapter(state, None, bge)
    entry = adapter.collections.get(pack.name)
    base, reranked, ms = {}, {}, []
    for q in questions:
        pages = bench_adapter.ranked_pages(entry, q["question"], bge, DEPTH)
        texts = [" ".join((pack / "pages" / f"{p}.md").read_text(errors="replace").split())[:CHARS] for p in pages]
        t = time.perf_counter()
        scores = list(model.rerank(q["question"], texts, batch_size=8)) if pages else []
        ms.append((time.perf_counter() - t) * 1000)
        base[q["qid"]] = pages[:10]
        reranked[q["qid"]] = [p for _, p in sorted(zip(scores, pages), key=lambda x: -x[0])][:10]
    report = {"pack": pack.name, "model": name, "depth": DEPTH, "chars": CHARS, "questions": len(questions), "load_s": round(load_s, 1),
              "rerank_ms_p50": round(statistics.median(ms), 1), "rerank_ms_p95": round(sorted(ms)[int(.95 * len(ms))], 1),
              "base": retrieval.score_run(base, qrels), "reranked": retrieval.score_run(reranked, qrels)}
    out.write_text(json.dumps(report | {"runs": {"base": base, "reranked": reranked}}))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
