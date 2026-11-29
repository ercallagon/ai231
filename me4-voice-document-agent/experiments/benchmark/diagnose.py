"""Retrieval diagnosis on an ingested held-out pack, with the stored BGE vectors (no re-embedding, no provider calls).

usage: diagnose.py PACK_DIR STATE BGE OUT_JSON
Reports: candidate recall at depth (absent vs ranked low), query instruction effect, fusion variants, truncation.
"""
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, os.environ.get("CRB_ROOT", "../me4-rag-bench"))  # the me4-rag-bench checkout
from crb.score import retrieval  # noqa: E402

from me4_voice import bench_adapter, index, progressive  # noqa: E402

INSTRUCTION = "Represent this sentence for searching relevant passages: "


def tokens(question):
    return list(dict.fromkeys(t for t in re.findall(r"[^\W_]+", question.casefold()) if t not in index.STOP_WORDS))[:32]


def fts_scores(db, question, depth=300):
    words = tokens(question)
    if not words:
        return {}
    rows = db.execute("SELECT path, bm25(evidence) AS s FROM evidence WHERE evidence MATCH ? ORDER BY s LIMIT ?",
                      (" OR ".join(f'"{w}"' for w in words), depth)).fetchall()
    out = {}
    for path, score in rows:
        out.setdefault(Path(path).stem, -score)  # bm25() is lower-is-better; best passage per page
    return out


def ranked(scores):
    return sorted(scores, key=lambda p: -scores[p])


def rrf(rankings, k=60, weights=None):
    total = {}
    for i, ranking in enumerate(rankings):
        for rank, page in enumerate(ranking, 1):
            total[page] = total.get(page, 0) + (weights[i] if weights else 1) / (k + rank)
    return ranked(total)


def minmax(scores):
    if not scores:
        return {}
    lo, hi = min(scores.values()), max(scores.values())
    return {p: (s - lo) / (hi - lo) if hi > lo else 1.0 for p, s in scores.items()}


def convex(a, b, alpha):
    a, b = minmax(a), minmax(b)
    return ranked({p: alpha * a.get(p, 0) + (1 - alpha) * b.get(p, 0) for p in set(a) | set(b)})


def recall_at(run, qrels, k):
    vals = []
    for qid, pages in run.items():
        rel = {p for p, g in qrels.get(qid, {}).items() if g > 0}
        if rel:
            vals.append(len(rel & set(pages[:k])) / len(rel))
    return round(100 * sum(vals) / len(vals), 1)


def main():
    pack, state, bge, out = (Path(a) for a in sys.argv[1:5])
    questions = [json.loads(line) for line in (pack / "questions.jsonl").open()]
    qrels = retrieval.normalize_qrels([json.loads(line) for line in (pack / "qrels.jsonl").open()])
    entry = bench_adapter.Collections(state, None, bge).get(pack.name)
    db = sqlite3.connect(Path(entry["db"]).as_uri() + "?mode=ro", uri=True)
    rows = db.execute("SELECT v.vector, p.path, e.text FROM progressive_vectors v JOIN progressive_passages p ON "
                      "p.id=v.id JOIN evidence e ON e.rowid=p.fts").fetchall()
    matrix = np.stack([np.frombuffer(r[0], dtype="<f4") for r in rows])
    paths = [Path(r[1]).stem for r in rows]
    model = progressive.indexed_model(db, bge)
    tokenizer = model.model.tokenizer
    lengths = [len(tokenizer.encode(" ".join(r[2].split())).ids) for r in rows[:600]]
    pipes = [r[2].count("|") for r in rows[:600]]

    def dense_scores(text):
        q = np.asarray(next(model.query_embed(text)), dtype="<f4")
        sims = matrix @ q
        best = {}
        for i in np.argsort(-sims)[:300]:
            best.setdefault(paths[i], float(sims[i]))
        return best

    runs = {}
    for q in questions:
        d, di, f = dense_scores(q["question"]), dense_scores(INSTRUCTION + q["question"]), fts_scores(db, q["question"])
        variants = {
            "production": bench_adapter.ranked_pages(entry, q["question"], bge, 10),
            "fts": ranked(f), "dense": ranked(d), "dense_instr": ranked(di),
            "rrf60": rrf([ranked(d), ranked(f)]), "rrf60_instr": rrf([ranked(di), ranked(f)]),
            "rrf10_instr": rrf([ranked(di), ranked(f)], k=10),
            "rrf60_instr_fts2": rrf([ranked(di), ranked(f)], weights=[1, 2]),
        }
        for alpha in (0.3, 0.5, 0.7):
            variants[f"convex{alpha}_instr"] = convex(di, f, alpha)
        for name, pages in variants.items():
            runs.setdefault(name, {})[q["qid"]] = pages[:200]
    report = {"pack": pack.name, "questions": len(questions),
              "tokens_p50_p90_max": [int(np.percentile(lengths, 50)), int(np.percentile(lengths, 90)), max(lengths)],
              "share_over_512_tokens": round(sum(n > 512 for n in lengths) / len(lengths), 3),
              "pipes_per_passage_p50": int(np.percentile(pipes, 50)), "variants": {}}
    for name, run in runs.items():
        top10 = {qid: pages[:10] for qid, pages in run.items()}
        score = retrieval.score_run(top10, qrels)
        report["variants"][name] = {"ndcg10": round(score["ndcg10"], 1), "recall10": round(score["recall10"], 1),
                                    "recall50": recall_at(run, qrels, 50), "recall100": recall_at(run, qrels, 100)}
    out.write_text(json.dumps(report | {"runs": {k: {q: v[:20] for q, v in r.items()} for k, r in runs.items()}}))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
