"""Lexical variants (FTS5 unicode61 vs porter stemming) and their fusion with stored BGE vectors; true page lengths.

usage: diagnose_lexical.py PACK_DIR STATE BGE OUT_JSON
"""
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from diagnose import INSTRUCTION, convex, ranked, recall_at, retrieval, rrf, tokens  # noqa: E402

from me4_voice import bench_adapter, progressive  # noqa: E402


def fts_index(rows, tokenizer):
    db = sqlite3.connect(":memory:")
    db.execute(f"CREATE VIRTUAL TABLE t USING fts5(page UNINDEXED, text, tokenize='{tokenizer}')")
    db.executemany("INSERT INTO t VALUES (?, ?)", ((page, text) for page, text in rows))
    return db


def lexical(db, question, depth=300):
    words = tokens(question)
    if not words:
        return {}
    out = {}
    for page, score in db.execute("SELECT page, bm25(t) s FROM t WHERE t MATCH ? ORDER BY s LIMIT ?",
                                  (" OR ".join(f'"{w}"' for w in words), depth)):
        out.setdefault(page, -score)
    return out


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
    tok = model.model.tokenizer
    tok.no_truncation()
    lengths = [len(tok.encode(" ".join(r[2].split())).ids) for r in rows]
    plain = fts_index([(paths[i], r[2]) for i, r in enumerate(rows)], "unicode61")
    porter = fts_index([(paths[i], r[2]) for i, r in enumerate(rows)], "porter unicode61")
    runs = {}
    for q in questions:
        qv = np.asarray(next(model.query_embed(INSTRUCTION + q["question"])), dtype="<f4")
        sims, dense = matrix @ qv, {}
        for i in np.argsort(-sims)[:300]:
            dense.setdefault(paths[i], float(sims[i]))
        f, fp = lexical(plain, q["question"]), lexical(porter, q["question"])
        for name, pages in {"fts": ranked(f), "fts_porter": ranked(fp), "convex0.5": convex(dense, f, 0.5),
                            "convex0.5_porter": convex(dense, fp, 0.5), "rrf60_porter": rrf([ranked(dense), ranked(fp)]),
                            "convex0.4_porter": convex(dense, fp, 0.4), "convex0.6_porter": convex(dense, fp, 0.6)}.items():
            runs.setdefault(name, {})[q["qid"]] = pages[:100]
    report = {"pack": pack.name, "passages": len(rows),
              "tokens_p50_p90_max": [int(np.percentile(lengths, 50)), int(np.percentile(lengths, 90)), max(lengths)],
              "share_over_512": round(float(np.mean(np.array(lengths) > 512)), 3), "variants": {}}
    for name, run in runs.items():
        s = retrieval.score_run({k: v[:10] for k, v in run.items()}, qrels)
        report["variants"][name] = {"ndcg10": round(s["ndcg10"], 1), "recall10": round(s["recall10"], 1),
                                    "recall100": recall_at(run, qrels, 100)}
    out.write_text(json.dumps(report))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
