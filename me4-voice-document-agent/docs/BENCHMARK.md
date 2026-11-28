# Class RAG benchmark readiness (2026-11-28; laptop only, Pi offline, nothing deployed)

Swift runs the class benchmark [me4-rag-bench](https://github.com/airimonda/me4-rag-bench) through a thin HTTP adapter, `src/me4_voice/bench_adapter.py`. It reuses Swift's own components and adds no separate RAG engine. All evidence below is from the laptop (x86_64 WSL2). Every Pi number is an estimate until the Pi gates pass.

| Item | Value |
| --- | --- |
| Benchmark revision | `eef79dd7a35edd1df27b7f8884e28c5a8e9754fc` (crb 0.1.0), cloned read-only at `~/benchmarks/me4-rag-bench`; its 74 tests pass (2 skipped) |
| Swift base | Baseline 3+ `5d4d36a` (release candidate `e1bff4cbf355`), preserved unchanged |
| Branch | `codex/me4-bench-readiness`, worktree `~/worktrees/me4-bench` (local only, not pushed) |
| Commits | `a88ddf0` adapter and tests; `0bc8461` ingest deadline; `d250ee2` cumulative spend ledger; `79fbbd3` pruning threshold; `7e55513` table-row quotes and rejection details; `269d4df` punctuation and retry feedback |
| Regression | Full suite with assets: 356 passed, 1 skipped, 188 subtests, 267 s, 481 MiB peak RSS (Baseline 3+: 335 passed) |
| Evidence | Ignored `scratch/bench-readiness/` (scripts, results, logs). Benchmark runs are in `~/benchmarks/runs/`; the spend ledger is `~/benchmarks/spend/` |

## Readiness matrix

The matrix uses these labels:
- **met**: verified on the laptop;
- **met (mock)**: verified with offline doubles;
- **Pi**: needs the Pi;
- **official**: needs the class run.

| Requirement (ADAPTER.md, METHOD.md, GUIDE.md) | Swift implementation | Status |
| --- | --- | --- |
| `GET /health` returns name and version | `swift-me4` plus a 12-hex commit and the model | met (crb check) |
| `POST /ingest {collection, dir}` returns `{ok, pages}` when ready, within 3,600 s | Progressive ingest into one SQLite index per collection and source folder: native text, then OCR, then local BGE. Each page's `.md` is its text, and its `.png` is kept as the original image (OCRed only when the markdown is empty). A repeated ingest resumes in 2–4 s. By the deadline (default 3,300 s), it replies `complete: false` while vectors finish in the background; FTS serves until then. | met; Pi duration unverified |
| Page ids `<doc_id>__p<n>` | Passage path stem, so no mapping table is needed | met |
| `POST /retrieve` returns at most k distinct page ids, best first, within 30 s | Swift's hybrid ranking (BGE + FTS5 + heading fusion) at depth max(3k, 24), mapped to pages and deduplicated. Unknown collection: `{"pages": []}`. | met (laptop p50 56–94 ms) |
| Collection isolation | Separate database and source folder per collection | met (mock) |
| `/answer` mode `e2e` | Top 5 pages from the collection's own ranking, with full page markdown (8,000 characters per page, 24,000 total), then a verified short answer | met (dev and held-out) |
| `/answer` mode `gold` (no search) | Only the supplied `context` pages; the index is never touched. `image_path` None is accepted (the preflight probe). | met (mock, dev smoke) |
| `/answer` mode `web` (5 HTML files and `query_time` only) | stdlib HTML text extraction (scripts, styles and head dropped; table cells kept apart), 1,500-character chunks, and Swift's lexical ranking in a throwaway in-memory index (top 8). Page name, URL and last-modified date label each passage, and `query_time` is in the prompt. No Tavily and no internet: a test fails if `research.search` is called. | met (mock, dev smoke) |
| CRAG: "I don't know" and "invalid question" | Abstention returns "I don't know". "invalid question" is allowed only in web mode, only when the model flags a false premise. crb scores "invalid question" on a valid question as −1, so the premise prompt is conservative. | met (mock); untested on real CRAG |
| Short answers, citations | `grounded.py`: a phrase answer plus 1–4 verbatim quotes by evidence ID. Every figure must appear in a quote or the question, or be the exact result of a stated calculation over quoted operands. A pixel reading must name an attached original image. One correction is allowed; otherwise it abstains. `cited` lists the page ids of the quotes and images; `[]` in web mode. | met |
| Streaming (SSE `delta`, then `done`) | Genuine SSE, but the answer is released as one delta only after verification (Swift's verified-before-spoken rule). TTFT equals total answer time; crb scores this the same as JSON. Laptop dev smoke: TTFT p50 1.47 s, p90 1.99 s. | met; streaming the answer itself is a deliberate non-goal |
| Token proxy `http://127.0.0.1:8790/v1` | `ME4_OPENROUTER_BASE` redirects every OpenRouter call (`openrouter.endpoint()`). Plain HTTP is accepted only on loopback; credentials in the URL are refused. | met: 22/22 smoke calls in `proxy.jsonl`, cost equal to the adapter ledger |
| Resume (`crb run --resume`) | crb skips answered questions. Re-ingest reuses the index (2–4 s). | met (re-ingest); resume itself not exercised |
| Report and preflight | `crb check --smoke`: 0 failed (vcgencmd WARN on the laptop). `crb run --smoke --no-judge` completed 30/30 with 0 errors. | met |
| Bounded spend | `ME4_BENCH_BUDGET_USD` with a shared `ME4_BENCH_LEDGER` re-read before each answer; each answer is admitted only if spent + $0.005 ≤ ceiling | met (mock) |
| Integrity | No class-v1 questions, answers, qrels or judge output were used. Tuning used only crb's dev packs and independent ViDoRe V3 packs (pharmaceuticals, finance_en, energy). The evaluator, sampling and metrics are untouched. | met |
| ARM64, dependencies, storage | The adapter uses only the stdlib plus existing Swift dependencies (FastEmbed and numpy, already on the Pi). Import costs 0.12 s and 28 MiB. crb needs its own venv (`requests`; `pyarrow` to build packs). Indexes are 13–26 MiB per 2.2k–2.9k-page pack. | met on paper; Pi |
| Ingest time on the Pi | Laptop: 2,313 pages in 592 s; 2,942 in 961 s; 2,225 in 758 s (2 BGE threads; 4 threads were not faster). Pi estimate: HR about 23 min, CS about 32 min, against a 60 min limit. | Pi |
| Official run | Not run. `--official` and `--full` were never used. | official |

## Changes and why

1. **Retrieval depth.** `index.retrieve`, `progressive.retrieve_dense` and `retrieve_evidence` take a `limit`. The default of 6 is unchanged for every existing caller.
2. **Ingest filter.** `progressive.ingest(include=)` lets the adapter skip each page's PNG when its markdown has text. This avoids indexing a page twice (OCR text plus markdown) and avoids hours of Pi OCR.
3. **Proxy routing.** `openrouter.endpoint()` reads `ME4_OPENROUTER_BASE`.
4. **Short verified answers.** `grounded.py` supplies short verified answers (see the matrix). Swift's existing cited answers are verbatim quotes; that path is unchanged.
5. **Common-word pruning only above 20,000 passages** (was 1,000). On the held-out packs, dropping words found in more than 5% of passages removed topical words:

   | Pack | Production nDCG@10 | Unpruned nDCG@10 |
   | --- | --- | --- |
   | Finance | 41.3 | 50.9 |
   | Pharma | 55.2 | 56.7 |
   | Energy | 21.0 | 25.2 |

   The extra cost is about 10 ms per query (pharma lexical p50 13 → 23 ms). The 71k-passage site keeps its latency fix, and site-24 (659 passages) is unchanged.
6. **Table-row quotes.** Quote matching ignores markdown table and emphasis marks, typographic quotes and dashes, and sentence punctuation at word ends. Words and figures must still match exactly. Finance pages are mostly `| cell |` tables, so 3 of 12 held-out answers had failed verification. Misread figures, skipped cells, ellipses and corrected source text are still refused, as checked offline against the recorded rejections.
7. **Rejection details.** The retry feedback names the rejected quote, and every rejection's reason and quote are kept in the usage ledger.
8. **Ingest deadline** and an optional `ME4_BGE_THREADS` setting.

## Evidence (laptop)

### Dev packs (`crb fetch --dev`; synthetic, 12 pages, 8 + 6 questions; no judge)

`runs/0000000/20261128-100553`:
- **Retrieval:** nDCG@10 81.7, recall@10 100.
- **Gold:** 8/8 answered, all matching the reference by inspection.
- **e2e:** 7/8 answered. dv-4 said "Dock D" (the future dock, wrong). dv-8 abstained, because its second gold page ranked 6th.
- **CRAG:** answered dc-1 and dc-6. Abstained on dc-2 to dc-5, whose synthetic pages say only "Fact: X." without the subject, or nothing at all (see benchmark observations).
- **Cost and speed:** $0.0178 for 22 calls (proxy = ledger); TTFT p90 1.99 s; adapter RSS max 441 MiB.

### Held-out page retrieval (crb's metric code; no model calls; final code)

Independent ViDoRe V3 packs that are not in the class benchmark, built in crb's page layout by `scratch/bench-readiness/heldout_pack.py`:

| Pack (pages, English questions) | Swift nDCG@10 / recall@10 | crb reference BM25 | Swift p50 / p95 |
| --- | --- | --- | --- |
| Pharmaceuticals (2,313, 364) | **56.7** / 63.0 | 55.9 / 61.4 | 56 / 108 ms |
| Finance (2,942, 309) | 50.9 / 57.3 | **53.1** / 57.7 | 94 / 149 ms |
| Energy: French documents, English questions (2,225, 308) | **25.2** / 32.4 | 16.4 / 21.3 | 66 / 113 ms |

Pharma and energy were used to choose the change; finance confirmed it. Before the pruning change, Swift's means were 39.2 overall and 48.3 on the English packs. After it, Swift averages 44.3 overall and 53.8 on the English packs, against 41.8 and 54.5 for BM25. Dense BGE-small is the weak component on English (finance dense alone: 36.9). On English the hybrid is at parity with BM25; its advantage is cross-lingual.

### Held-out end-to-end answers (live; 12 fixed picks, indices 0, 5, … 25 of pharma and finance)

These were judged by my own reading against the gold answers, not by the class judge.

| | Baseline 3+ `ask` (its own code) | Benchmark adapter |
| --- | --- | --- |
| Answered | 8/12 | 7/12 (one recovered by the image-ID fix in a labelled re-run of the 5 verification failures) |
| Clearly wrong | 1 (finance-20: a generic strategy sentence instead of the allocation) | 0 |
| Form | verbatim quote fragments, often long table rows | short phrases ("1962", "Yes, …") |

The remaining adapter abstentions are honest:
- 4 quotes failed verification for real reasons: a misread 493 → 49, stitched table cells, an ellipsis, and model-corrected source text;
- 1 was insufficient evidence.

The source text of finance-15 (`citigroup_2024__p108`) is scrambled in the dataset's markdown, which no verbatim check can pass.

## SOTA screen for the demonstrated gaps

| Gap | Candidate | Label | Outcome |
| --- | --- | --- | --- |
| English page ranking (dense component weak) | Cross-encoder rerank (FastEmbed `TextCrossEncoder`, local, no provider calls) | measured (`rerank-*.json`) | **Rejected.** `Xenova/ms-marco-MiniLM-L-6-v2` over the top 30 pages (2,000 characters each): pharma nDCG@10 56.4 → 60.7, but 2.8 s p50 per question on the laptop (about 10 s on the Pi). Over the top 20 pages (1,000 characters each): pharma 56.3 → 58.1 at 1.24 s p50, but finance 49.3 → **39.6** at 1.9 s p50; the MS MARCO model misranks table-heavy pages. `jina-reranker-v1-tiny-en` was stopped after 12 min on 364 questions (about 1 GB RSS), already slower than MiniLM. |
| Same | Larger or multilingual embedders (bge-base, multilingual-e5-small, BGE-M3) | read | Not adopted: 3–15× BGE-small's ingest compute, against a Pi ingest already estimated at 23–32 min of the 60 min limit |
| Visual pages | ColPali / ColModernVBERT page embeddings | measured earlier (`SOTA.md`, Baseline 3+) | Rejected: 2.4 GiB RSS after one image; 26.7 s per image |
| Visual pages | Selective cloud captions (Baseline 3+ `visual_captions`) | measured earlier | Available but off. ViDoRe pages all have markdown, and captioning 2,470 class pages would spend the budget. Answers use the original page image when the question is visual or the markdown is under 200 characters. |
| Multi-page completeness | More e2e pages (5 now) | dev only | Not changed. dv-8's second gold page ranked 6th; widening costs tokens on every answer and was not measured on held-out data. |
| CRAG temporal and false premise | Swift research period checks (`research.period`, `dated`) as a hard filter | read | Not used as a filter; CRAG page dates are often absent. `query_time` and each page's last-modified date are given to the model instead. |
| Streaming | Release the answer while the model writes it | design | Rejected: crb's answer is the concatenation of deltas and cannot be retracted after a failed check. The answer field is the last few tokens anyway. |

## Expected official costs and resources (class-v1: 533 retrieval questions; 200 gold, 200 e2e and 400 CRAG answers)

| Item | Estimate | Basis |
| --- | --- | --- |
| System model cost | about $1.4 (range $1.1–1.9) | Gemini 3.1 Flash Lite at $0.25/M input and $1.50/M output. Held-out e2e cost $0.0022 per answer including corrections; gold about $0.002; CRAG (8 × 1,500-character chunks) about $0.0014. |
| System tokens | about 4M | 1–7k prompt tokens per call; about 1.4 calls per answer |
| Judges | about $1.90 on the class judge key | GUIDE.md |
| Captioning | $0 | Captions off; original images are attached at answer time only |
| Retrieval | $0 | Local |
| Ingest | HR about 23 min, CS about 32 min on the Pi (estimate) | Laptop page rate × 3.7, the laptop:Pi BGE ratio from site-24 and site-360 |
| Total wall time | about 1.5 h plus ingest | GUIDE.md plus the above |
| Memory | adapter peak about 1.0 GiB during ingest, 0.44 GiB while answering | laptop RSS |
| Disk | crb data 1.2 GB; indexes about 40 MiB; crb venv 0.2 GB | measured |

## Pi setup, preflight and smoke (for the next Pi session; not run)

Prerequisites:
- the Pi is reachable;
- this branch's code is staged as a release folder (`deploy/pi/UPGRADE.md` step 1) at `~/swift-me4/releases/<rev>`;
- the production services stay as they are.

The adapter reuses the installed Swift venv, because requirements are unchanged.

```bash
# 1. crb in its own venv (about 2.5 GB free needed), then the dev packs (offline)
git clone https://github.com/airimonda/me4-rag-bench ~/me4-rag-bench && cd ~/me4-rag-bench && git checkout eef79dd7a35e
bash scripts/install_pi.sh && . .venv/bin/activate && crb fetch --dev

# 2. Start the adapter as a transient user unit: secrets come from the env file, never through a shell
PY=$(sed -n 's/^ME4_PYTHON=//p' ~/.config/me4-voice/pi-lan.env)
BGE=$(sed -n 's/^ME4_BGE_MODEL=//p' ~/.config/me4-voice/pi-lan.env)
TESS=$(sed -n 's/^ME4_TESSDATA=//p' ~/.config/me4-voice/pi-lan.env)
REL=~/swift-me4/releases/<rev>
systemd-run --user --unit swift-bench -p MemoryMax=2G -p EnvironmentFile=%h/.config/me4-voice/pi-lan.env \
  -E PYTHONPATH=$REL/src -E ME4_OPENROUTER_BASE=http://127.0.0.1:8790/v1 -E ME4_BENCH_BUDGET_USD=<approved> \
  -E ME4_BENCH_LEDGER=%h/bench-state/openrouter-ledger.jsonl \
  $PY -m me4_voice.bench_adapter --state %h/bench-state --tessdata $TESS --bge-model $BGE
curl -s http://127.0.0.1:8000/health

# 3. Preflight and the smoke run (dev packs; no judge spend)
crb check --smoke --no-judge
crb run --smoke --no-judge

# 4. Official run, only after approval: needs `crb fetch` (1.2 GB) and the class judge key
export CRB_JUDGE_KEY=...      # from the teaching team
crb check && crb run          # default mode is --official; never --full
```

## Remaining gates (none verified)

| Gate | Pass criterion |
| --- | --- |
| Pi smoke | `crb check --smoke --no-judge` passes with 0 failures. `crb run --smoke --no-judge` gives 30/30 with 0 errors, and `proxy.jsonl` cost equals the adapter ledger. |
| Pi ingest time | Each class pack finishes (`complete: true`) inside 3,300 s. If the deadline reply is used, record it; retrieval during that window is FTS only. |
| Pi memory and thermals | Adapter under `MemoryMax=2G`; crb health shows no throttling during ingest. Swift's production services may need to stay idle during the run. |
| Official run | The approved budget is set as `ME4_BENCH_BUDGET_USD`; the class judge key is provided; `crb run` completes; the report is kept. |
| Keys and authorizations | The OpenRouter key is already in `pi-lan.env`. Still needed: an authorized system budget for the official run (about $1.4–1.9, above this task's $0.0908), the teaching team's `CRB_JUDGE_KEY` (judges about $1.90), and permission to download the 1.2 GB packs on the Pi. |

## Benchmark observations (reported separately; nothing was changed in crb)

1. **Dev CRAG pages don't exercise grounded answering.** Each dev page states "Fact: X." without the subject (dc-2 to dc-4), or contains no fact (dc-5). A system that answers only from page text abstains; a system that guesses scores. Suggestion: write the fact with its subject.
2. **Misleading `crb check` hint.** Without `--smoke`, `crb check` fails on a dev-only data folder ("Sample 'class-v1' not found"). Its hint, "run `crb fetch` (or `crb fetch --dev`)", does not help in the `--dev` case: the fix is `crb check --smoke`.
