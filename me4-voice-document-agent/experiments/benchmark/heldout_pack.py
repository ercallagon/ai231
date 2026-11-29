"""Build a held-out ViDoRe V3 pack (not in the class benchmark) in crb's on-disk layout, text first.

usage: heldout_pack.py DATASET PACK_ID OUT_DATA_DIR [--images N]
  DATASET   e.g. vidore_v3_energy (never vidore_v3_hr or vidore_v3_computer_science: those are the class packs)
  --images  also fetch the page images of the first N English questions' gold pages (PNG, for answer tests)

Markdown comes from the datasets-server rows API (no images); queries and qrels from the small parquet files.
Pages without a fetched image get no .png, so a text-only pack is honest about what it holds.
"""
import io
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, os.environ.get("CRB_ROOT", "../me4-rag-bench"))  # the me4-rag-bench checkout
from crb.data import packs  # noqa: E402  (page_id_for: the benchmark's own page-id rule)

CLASS_PACKS = {"vidore_v3_hr", "vidore_v3_computer_science"}
ROWS = "https://datasets-server.huggingface.co/rows?dataset=vidore%2F{ds}&config={cfg}&split=test&offset={o}&length=100"
PARQUET = "https://huggingface.co/datasets/vidore/{ds}/resolve/refs%2Fconvert%2Fparquet/{cfg}/test/0000.parquet"


def get(url, tries=3):
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "heldout-pack"}),
                                        timeout=60) as response:
                return response.read()
        except OSError:
            if attempt == tries - 1:
                raise
            time.sleep(2 + 3 * attempt)


def main():
    ds, pack, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    images = int(sys.argv[sys.argv.index("--images") + 1]) if "--images" in sys.argv else 0
    if ds in CLASS_PACKS:
        raise SystemExit("refusing: that is a class benchmark pack")
    import pyarrow.parquet as pq

    root = out / "packs" / pack
    pages = root / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    corpus, offset, total = {}, 0, None
    while total is None or offset < total:
        data = json.loads(get(ROWS.format(ds=ds, cfg="corpus", o=offset)))
        total = data["num_rows_total"]
        for item in data["rows"]:
            row = item["row"]
            pid = packs.page_id_for(row["doc_id"], row["page_number_in_doc"])
            corpus[int(row["corpus_id"])] = (pid, (row.get("image") or {}).get("src"))
            (pages / f"{pid}.md").write_text(row.get("markdown") or "", encoding="utf-8")
        offset += 100
        time.sleep(0.3)
    queries = pq.read_table(io.BytesIO(get(PARQUET.format(ds=ds, cfg="queries")))).to_pylist()
    qrels = pq.read_table(io.BytesIO(get(PARQUET.format(ds=ds, cfg="qrels")))).to_pylist()
    questions = {}
    for row in queries:
        if (row.get("language") or "").strip().lower() != "english":
            continue
        types = row.get("query_types") or []
        questions[row["query_id"]] = {
            "qid": f"{pack}-{row['query_id']}", "pack": pack, "question": row["query"], "answer": row["answer"] or "",
            "alt_answers": [], "qtype": str(types[0]) if len(types) else "unknown",
            "content_type": [str(c) for c in (row.get("content_type") or [])], "query_time": None, "gold_pages": []}
    gold, qrel_rows = {}, []
    for i, row in enumerate(qrels):
        q, page = questions.get(row["query_id"]), corpus.get(int(row["corpus_id"]))
        if q and page:
            qrel_rows.append({"qid": q["qid"], "page_id": page[0], "score": int(row["score"])})
            if row["score"] > 0:
                gold.setdefault(row["query_id"], []).append((-int(row["score"]), i, page[0]))
    for query_id, ranked in gold.items():
        questions[query_id]["gold_pages"] = [pid for _, _, pid in sorted(ranked)]
    ordered = [questions[k] for k in sorted(questions)]
    with (root / "questions.jsonl").open("w") as f:
        f.writelines(json.dumps(q) + "\n" for q in ordered)
    with (root / "qrels.jsonl").open("w") as f:
        f.writelines(json.dumps(r) + "\n" for r in qrel_rows)
    fetched = 0
    if images:
        src = {pid: url for pid, url in corpus.values()}
        wanted = list(dict.fromkeys(pid for q in ordered[:images] for pid in q["gold_pages"]))
        from PIL import Image  # the cached assets are JPEG; crb packs hold PNG
        for pid in wanted:
            if src.get(pid):
                Image.open(io.BytesIO(get(src[pid]))).convert("RGB").save(pages / f"{pid}.png", optimize=True)
                fetched += 1
    (root / "manifest.json").write_text(json.dumps({
        "pack": pack, "source": f"https://huggingface.co/datasets/vidore/{ds}", "license": "CC BY 4.0",
        "version": "heldout-1", "counts": {"pages": len(corpus), "questions": len(ordered), "qrels": len(qrel_rows),
                                           "images": fetched}}, indent=1))
    print(json.dumps({"pack": pack, "pages": len(corpus), "questions": len(ordered), "with_gold": len(gold),
                      "qrels": len(qrel_rows), "images": fetched}))


if __name__ == "__main__":
    main()
