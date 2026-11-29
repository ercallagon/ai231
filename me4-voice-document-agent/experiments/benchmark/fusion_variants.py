"""Hybrid-fusion candidates built from Swift's production primitives, scored through the adapter's ranked_pages.

usage: fusion_variants.py PACK_DIR STATE BGE OUT_JSON
Each variant replaces progressive.retrieve_dense only; FTS5 query building, selective tokens, heading matches,
visual hints, excerpts and the linked-passage step are Swift's own. Local only; no provider calls.
"""
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from diagnose import recall_at, retrieval  # noqa: E402

from me4_voice import bench_adapter, index, progressive  # noqa: E402

INSTRUCTION = "Represent this sentence for searching relevant passages: "
PRODUCTION = progressive.retrieve_dense


def lexical_scored(db, question, depth):
    tokens = list(dict.fromkeys(t for t in index.re.findall(r"[^\W_]+", question.casefold())
                                if t not in index.STOP_WORDS))[:32]
    if not tokens:
        return [], []
    query = " OR ".join(f'"{t}"' for t in index.selective_tokens(db, tokens))
    rows = db.execute("SELECT *, bm25(evidence) AS score FROM evidence WHERE evidence MATCH ? "
                      "ORDER BY score, rowid LIMIT ?", (query, depth)).fetchall()
    return [(index.excerpt({k: r[k] for k in r.keys() if k != "score"}), -r["score"]) for r in rows], tokens


def normalized(pairs):
    if not pairs:
        return {}
    values = [score for _, score in pairs]
    lo, hi = min(values), max(values)
    return {row["id"]: ((score - lo) / (hi - lo) if hi > lo else 1.0) for row, score in pairs}


def rrf(rankings, k=60):
    scores, best, rows = {}, {}, {}
    for ranking in rankings:
        for rank, row in enumerate(ranking, 1):
            rows.setdefault(row["id"], row)
            scores[row["id"]] = scores.get(row["id"], 0) + 1 / (k + rank)
            best[row["id"]] = min(best.get(row["id"], rank), rank)
    return [rows[key] for key in sorted(scores, key=lambda key: (-scores[key], best[key]))]


def candidate(instruction, fusion, alpha=0.5, depth=100):
    def retrieve_dense(db, question, model_path, *, visual_hints=True, limit=6):
        model = progressive.indexed_model(db, model_path)
        (ids, hint_rows), vectors = progressive.vector_matrix(db, visual_hints)
        if not ids:
            return index.retrieve(db, question, limit)
        query = next(model.query_embed((INSTRUCTION if instruction else "") + question))
        sims = vectors @ query
        hits = np.argsort(-sims, kind="stable")[:max(depth, limit)]
        picked = [ids[i] for i in hits]
        text = progressive.passages_by_id(db, {i for i in picked if not isinstance(i, tuple)}
                                          | {hint_rows[i]["id"] for i in picked if isinstance(i, tuple)})
        semantic = []
        for i, identity in zip(hits, picked):
            if isinstance(identity, tuple):
                row = hint_rows[identity]
                semantic.append((progressive.excerpt(row | {"text": text.get(row["id"], {}).get("text", "")}),
                                 float(sims[i])))
            elif identity in text:
                semantic.append((progressive.excerpt(text[identity]), float(sims[i])))
        lexical, tokens = lexical_scored(db, question, max(depth, limit))
        if fusion == "rrf":
            fused = rrf([[r for r, _ in lexical], [r for r, _ in semantic]])
        else:
            dense_n, lex_n = normalized(semantic), normalized(lexical)
            rows = {row["id"]: row for row, _ in lexical + semantic}
            fused = [rows[key] for key in sorted(rows, key=lambda key: -(alpha * dense_n.get(key, 0)
                                                                          + (1 - alpha) * lex_n.get(key, 0)))]
        headed = index.heading_matches(db, tokens, limit) if tokens else []
        if headed:
            fused = rrf([fused[:limit], headed])
        rows = fused[:limit]
        if linked := progressive.linked_passage(db, question, rows):
            rows = [rows[0], linked, *(row for row in rows[1:] if row["id"] != linked["id"])]
        return rows[:limit]
    return retrieve_dense


VARIANTS = {
    "production": PRODUCTION,
    "rrf_instr_limit": candidate(True, "rrf", depth=0),
    "rrf_instr_d100": candidate(True, "rrf", depth=100),
    "convex0.5_noinstr_d100": candidate(False, "convex", 0.5, 100),
    "convex0.5_instr_d100": candidate(True, "convex", 0.5, 100),
    "convex0.5_instr_d300": candidate(True, "convex", 0.5, 300),
    "convex0.4_instr_d100": candidate(True, "convex", 0.4, 100),
    "convex0.6_instr_d100": candidate(True, "convex", 0.6, 100),
}


def main():
    pack, state, bge, out = (Path(a) for a in sys.argv[1:5])
    questions = [json.loads(line) for line in (pack / "questions.jsonl").open()]
    qrels = retrieval.normalize_qrels([json.loads(line) for line in (pack / "qrels.jsonl").open()])
    entry = bench_adapter.Collections(state, None, bge).get(pack.name)
    bench_adapter.ranked_pages(entry, "warm up", bge, 10)
    report = {"pack": pack.name, "questions": len(questions), "variants": {}}
    for name, function in VARIANTS.items():
        progressive.retrieve_dense = function
        run, seconds = {}, []
        for q in questions:
            started = time.perf_counter()
            run[q["qid"]] = bench_adapter.ranked_pages(entry, q["question"], bge, 10)
            seconds.append(time.perf_counter() - started)
        s = retrieval.score_run(run, qrels)
        report["variants"][name] = {"ndcg10": round(s["ndcg10"], 1), "recall10": round(s["recall10"], 1),
                                    "ms_p50": round(1000 * statistics.median(seconds)),
                                    "ms_p90": round(1000 * statistics.quantiles(seconds, n=10)[-1])}
        print(name, report["variants"][name], flush=True)
    progressive.retrieve_dense = PRODUCTION
    out.write_text(json.dumps(report))


if __name__ == "__main__":
    main()
