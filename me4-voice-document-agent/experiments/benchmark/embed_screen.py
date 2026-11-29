"""Dense representation screen: embed a held-out pack's passages with a candidate model, cache the vectors, and score
dense alone and score fusion (0.5) with Swift's FTS5 ranking. Local only; no provider calls.

usage: embed_screen.py PACK_DIR STATE BGE MODEL MAX_TOKENS VARIANT OUT_JSON [--sample N]
  VARIANT: raw (Swift's passage text) | clean (table and emphasis marks removed) | windows (512-token windows, max-sim)
  --sample N: time N passages only (throughput feasibility), no scoring
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from diagnose import convex, fts_scores, ranked, recall_at, retrieval  # noqa: E402

from me4_voice import bench_adapter  # noqa: E402

CACHE = Path(os.environ.get("ME4_EMBEDDER_CACHE", "scratch/embedders"))  # model downloads (ignored)
QUERY_PREFIX = {"BAAI/bge-small-en-v1.5": "Represent this sentence for searching relevant passages: ",
                "snowflake/snowflake-arctic-embed-xs": "Represent this sentence for searching relevant passages: ",
                "snowflake/snowflake-arctic-embed-s": "Represent this sentence for searching relevant passages: "}
MARKS = str.maketrans({"|": " ", "*": " ", "#": " ", "`": " "})


def load(name, max_tokens):
    from fastembed import TextEmbedding
    model = TextEmbedding(model_name=name, cache_dir=str(CACHE), threads=2)
    inner = getattr(model, "model", None)
    if inner is not None and getattr(inner, "tokenizer", None) is not None and hasattr(inner.tokenizer, "enable_truncation"):
        inner.tokenizer.enable_truncation(max_length=max_tokens)
    return model


def texts_for(rows, variant, tokenizer=None):
    out, owner = [], []
    for i, (_, text) in enumerate(rows):
        text = " ".join(text.split())
        if variant in ("clean", "windows"):
            text = " ".join(text.translate(MARKS).split())
        if variant == "windows" and tokenizer is not None:
            ids = tokenizer.encode(text).offsets
            starts = list(range(0, len(ids), 480)) or [0]
            for s in starts[:4]:  # at most four windows (about 1,900 tokens) per page
                a, b = ids[s][0], ids[min(s + 480, len(ids)) - 1][1]
                out.append(text[a:b])
                owner.append(i)
            continue
        out.append(text)
        owner.append(i)
    return out, owner


def main():
    pack, state, bge = (Path(a) for a in sys.argv[1:4])
    name, max_tokens, variant, out = sys.argv[4], int(sys.argv[5]), sys.argv[6], Path(sys.argv[7])
    sample = int(sys.argv[sys.argv.index("--sample") + 1]) if "--sample" in sys.argv else None
    entry = bench_adapter.Collections(state, None, bge).get(pack.name)
    db = sqlite3.connect(Path(entry["db"]).as_uri() + "?mode=ro", uri=True)
    rows = [(Path(p).stem, t) for p, t in db.execute(
        "SELECT p.path, e.text FROM progressive_passages p JOIN evidence e ON e.rowid=p.fts WHERE p.embed ORDER BY p.fts")]
    model = load(name, max_tokens)
    tokenizer = None
    if variant == "windows":
        from tokenizers import Tokenizer
        tokenizer = Tokenizer.from_str(model.model.tokenizer.to_str())
        tokenizer.no_truncation()
    texts, owner = texts_for(rows[:sample] if sample else rows, variant, tokenizer)
    started = time.monotonic()
    vectors = np.asarray(list(model.passage_embed(texts, batch_size=16)), dtype="<f4")
    seconds = time.monotonic() - started
    report = {"pack": pack.name, "model": name, "max_tokens": max_tokens, "variant": variant, "passages": len(set(owner)),
              "vectors": len(texts), "embed_s": round(seconds, 1), "passages_per_s": round(len(set(owner)) / seconds, 2)}
    if sample:
        print(json.dumps(report))
        return
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-12
    questions = [json.loads(line) for line in (pack / "questions.jsonl").open()]
    qrels = retrieval.normalize_qrels([json.loads(line) for line in (pack / "qrels.jsonl").open()])
    prefix = QUERY_PREFIX.get(name, "")
    runs = {"dense": {}, "fusion0.5": {}}
    for q in questions:
        qv = np.asarray(next(model.query_embed(prefix + q["question"])), dtype="<f4")
        qv /= np.linalg.norm(qv) + 1e-12
        sims, dense = vectors @ qv, {}
        for i in np.argsort(-sims)[:400]:
            dense.setdefault(rows[owner[i]][0], float(sims[i]))
        runs["dense"][q["qid"]] = ranked(dense)[:100]
        runs["fusion0.5"][q["qid"]] = convex(dense, fts_scores(db, q["question"]), 0.5)[:100]
    for arm, run in runs.items():
        s = retrieval.score_run({k: v[:10] for k, v in run.items()}, qrels)
        report[arm] = {"ndcg10": round(s["ndcg10"], 1), "recall10": round(s["recall10"], 1),
                       "recall100": recall_at(run, qrels, 100)}
    out.write_text(json.dumps(report))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
