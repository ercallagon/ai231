# Class RAG benchmark readiness (2026-11-28; laptop only, Pi offline, nothing deployed)

Swift runs the class benchmark [me4-rag-bench](https://github.com/airimonda/me4-rag-bench) through a thin HTTP adapter, `src/me4_voice/bench_adapter.py`. It reuses Swift's own components and adds no separate RAG engine. All evidence below is from the laptop (x86_64 WSL2). Every Pi number is an estimate until the Pi gates pass.

| Item | Value |
| --- | --- |
| Benchmark revision | `eef79dd7a35edd1df27b7f8884e28c5a8e9754fc` (crb 0.1.0), cloned read-only at `~/benchmarks/me4-rag-bench`; its 74 tests pass (2 skipped) |
| Swift base | Baseline 3+ `5d4d36a` (release candidate `e1bff4cbf355`), preserved unchanged |
| Branch | `codex/me4-bench-readiness`, worktree `~/worktrees/me4-bench` (local only, not pushed) |
| Commits | Round 1 (reference candidate `f11262f`, tag `me4-bench-readiness-rc-f11262f91413`): `a88ddf0` adapter and tests; `0bc8461` ingest deadline; `d250ee2` cumulative spend ledger; `79fbbd3` pruning threshold; `7e55513` table-row quotes and rejection details; `269d4df` punctuation and retry feedback. Round 2: `b92cbc1` pinned retrieval mode; `107aea3` elided quotes; `5c147b4` score-fusion hybrid; `42067e7` opt-in reply recording. Round 3: `4cccb4b` token cap, text pages listed as images, qualifier-safe and wrap-aware elisions |
| Regression | Full suite with assets at `4cccb4b` (round 3): 361 passed, 1 skipped, 188 subtests, 180 s, 491 MiB peak RSS, 0 non-loopback connections. At `42067e7`: 357 passed, 1 skipped. Baseline 3+: 335 passed |
| Deployment candidate | `swift-me4-95789df6cbc1-aarch64.tar.gz` (round 3; code only on the deployed `57e7ecf065f2`; requirements unchanged), SHA-256 `23405c08d72575e8c8458c7c130fb03f853dc5ed3ecad573139519f8a574ef2c`, in ignored `scratch/bench-readiness/release/`; extracted checksums and 39 focused tests pass from the bundle. Earlier candidates, kept: round 2 `swift-me4-f5211d82c3da-aarch64.tar.gz` (`e07c7cc8…8cfb`, tag `me4-bench-readiness-rc-f5211d82c3da`) and round 1 `swift-me4-f11262f91413-aarch64.tar.gz` (`ba106fd2…a5b5`) |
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
| `POST /ingest {collection, dir}` returns `{ok, pages}` when ready, within 3,600 s | Progressive ingest into one SQLite index per collection and source folder: native text, then OCR, then local BGE. Each page's `.md` is its text, and its `.png` is kept as the original image (OCRed only when the markdown is empty). A repeated ingest resumes in 2–4 s. By the deadline (default 3,300 s), it replies `complete: false, retrieval: lexical` while vectors finish in the background. The collection stays pinned to FTS5 for every question until its next `/ingest`, so the scored ranking never changes mid-run; `/ingest` and `/health` declare the mode. | met (mock); Pi duration unverified |
| Page ids `<doc_id>__p<n>` | Passage path stem, so no mapping table is needed | met |
| `POST /retrieve` returns at most k distinct page ids, best first, within 30 s | Swift's hybrid ranking: normalised BGE cosine and FTS5 bm25 combined with equal weight over each ranking's top 100 passages, BGE's query instruction, heading matches by reciprocal rank. Taken at depth max(3k, 24), mapped to pages and deduplicated. Unknown collection: `{"pages": []}`. No model call at query time. | met (laptop p50 118–157 ms, p90 under 200 ms) |
| Collection isolation | Separate database and source folder per collection | met (mock) |
| `/answer` mode `e2e` | Top 5 pages from the collection's own ranking, with full page markdown (8,000 characters per page, 24,000 total), then a verified short answer | met (dev and held-out) |
| `/answer` mode `gold` (no search) | Only the supplied `context` pages; the index is never touched. `image_path` None is accepted (the preflight probe). | met (mock, dev smoke) |
| `/answer` mode `web` (5 HTML files and `query_time` only) | stdlib HTML text extraction (scripts, styles and head dropped; table cells kept apart), 1,500-character chunks, and Swift's lexical ranking in a throwaway in-memory index (top 8). Page name, URL and last-modified date label each passage, and `query_time` is in the prompt. No Tavily and no internet: a test fails if `research.search` is called. | met (mock, dev smoke) |
| CRAG: "I don't know" and "invalid question" | Abstention returns "I don't know". "invalid question" is allowed only in web mode, only when the model flags a false premise. crb scores "invalid question" on a valid question as −1, so the premise prompt is conservative. | met (mock); untested on real CRAG |
| Short answers, citations | `grounded.py`: a phrase answer plus 1–4 verbatim quotes by evidence ID. A quote may mark skipped words or table cells with "..." only when every piece occurs, in order, on one source line (one paragraph or table row), with bounded skips that never hide a negation or a qualifier (may, if, up to, approximately, …). A sentence hard-wrapped across lines counts as one line; table rows and list items never combine. A text page listed as an image is ignored and never grants pixel support. Every figure must appear in a quote or the question, or be the exact result of a stated calculation over quoted operands. A pixel reading must name an attached original image. One correction is allowed; otherwise it abstains. `cited` lists the page ids of the quotes and images; `[]` in web mode. | met |
| Streaming (SSE `delta`, then `done`) | Genuine SSE, but the answer is released as one delta only after verification (Swift's verified-before-spoken rule). TTFT equals total answer time; crb scores this the same as JSON. Laptop dev smoke: TTFT p50 1.47 s, p90 1.99 s. | met; streaming the answer itself is a deliberate non-goal |
| Token proxy `http://127.0.0.1:8790/v1` | `ME4_OPENROUTER_BASE` redirects every OpenRouter call (`openrouter.endpoint()`). Plain HTTP is accepted only on loopback; credentials in the URL are refused. | met: 22/22 smoke calls in `proxy.jsonl`, cost equal to the adapter ledger; round 2 re-checked with a mock upstream (22/22, $0) |
| Resume (`crb run --resume`) | crb skips answered questions. Re-ingest reuses the index (2–4 s). | met (re-ingest); resume itself not exercised |
| Report and preflight | `crb check --smoke`: 0 failed (vcgencmd WARN on the laptop). `crb run --smoke --no-judge` completed 30/30 with 0 errors: live at `269d4df`, and at `42067e7` against a mock upstream (`CRB_UPSTREAM`; no model, $0), nDCG@10 81.7 → 83.3. | met (live round 1; mock round 2) |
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

## Round 2: benchmark-driven optimisation (after `f11262f`; laptop, no paid inference)

### Retrieval diagnosis (stored vectors, crb's metric code; `diagnose*.json`, `lexical-*.json`)

| Component (nDCG@10 / recall@100) | Pharmaceuticals | Finance | Energy (French pages) |
| --- | --- | --- | --- |
| FTS5 bm25 alone | 56.2 / 83.3 | 52.2 / 88.6 | 17.8 / 56.4 |
| BGE alone, as queried in production (no instruction) | 50.3 / 83.1 | 36.9 / 70.8 | 22.1 / 56.8 |
| BGE alone with its query instruction | 53.0 / 84.9 | 37.4 / 71.3 | 24.1 / 60.2 |
| Production hybrid at `f11262f` (RRF over 30 candidates) | 56.7 / — | 50.9 / — | 25.2 / — |
| Hybrid recall@100 (any fusion) | about 88 | about 88 | about 67 |

Root causes:
- **Ranking, not candidate generation (English).** Relevant pages are in the top 100 for about 88% of English questions, but production keeps only 30 candidates per list and fuses by rank, so a strong match in one list counts no more than a weak one. Energy also misses a third of its relevant pages in the top 100: cross-lingual matching is the limit there.
- **The dense component is weak on English.** BGE-small alone trails FTS5 by 3 points on pharma and 15 on finance. Its documented retrieval instruction was missing (worth 0.5–2.7 points on its own).
- **Long pages are truncated for BGE.** 81% of finance and 78% of energy pages exceed 512 tokens (median 826 and 901), so BGE sees the first part of the page only. Table pipes spend part of that window.
- **Lexical variants don't help.** Porter stemming: finance −1.3, pharma +0.8, energy +3.4. Pruning was already fixed in round 1.

### Changes adopted

1. **Score fusion** (`progressive.retrieve_dense`, `5c147b4`): a convex combination of min-max-normalised BGE cosine and FTS5 bm25, equal weight (untuned), over each ranking's top 100 passages, with BGE's query instruction. Heading matches still fuse by reciprocal rank, as in FTS-only retrieval. Stored vectors are unchanged, so no re-embedding is needed and the change applies to every existing index, including Swift's own document answers. Basis: Bruch et al., "An Analysis of Fusion Functions for Hybrid Retrieval" (ACM TOIS 2023), which finds convex combination at least as good as RRF; the BGE v1.5 model card for the instruction.
2. **Pinned retrieval mode** (`b92cbc1`): a collection whose ingest hits the deadline is pinned to FTS5 until its next `/ingest`, instead of switching to the hybrid when vectors land mid-run.
3. **Verifiable elided quotes** (`107aea3`): see the matrix. This replaces the old retry advice to quote a row label and a value separately, which tied neither to a row.
4. **Opt-in reply recording** (`42067e7`): `ME4_BENCH_REPLIES` keeps each parsed reply with its evidence IDs, so verification changes can be replayed offline (`scratch/bench-readiness/replay.py`). It is for development and held-out runs only, never class-v1.

### Results (held-out ViDoRe V3, crb's metric code, through the adapter's `ranked_pages`)

| Pack | `f11262f` nDCG@10 / recall@10 | Round 2 nDCG@10 / recall@10 | crb BM25 | Round 2 latency p50 / p90 |
| --- | --- | --- | --- | --- |
| Pharmaceuticals | 56.7 / 63.0 | **58.9** / 64.6 | 55.9 / 61.4 | 118 / 169 ms |
| Finance | 50.9 / 57.3 | **53.0** / 59.0 | 53.1 / 57.7 | 157 / 198 ms |
| Energy | 25.2 / 32.4 | **28.0** / 34.1 | 16.4 / 21.3 | 125 / 178 ms |

Swift now leads BM25 on pharma (+3.0) and energy (+11.6), and is level on finance (−0.1). The fusion cost is about 20 ms per question on the laptop. On a synthetic 74.5k-passage index, the deeper lexical list costs 14 ms more (p50 63 → 77 ms), so the large-site latency fix holds. Fusion weight sensitivity, finance: 0.4 gives 54.6, 0.5 gives 53.0, 0.6 gives 48.9; pharma and energy vary by under 1 point between 0.4 and 0.6 except energy at 0.4 (25.9). The weight stays at the a-priori 0.5, not the best held-out value.

Evidence that reaches the e2e answer call (top 5 pages within the 24,000-character budget; `e2e-coverage.txt`):

| Pack | Any gold page shown, `f11262f` → round 2 | All gold pages shown |
| --- | --- | --- |
| Pharmaceuticals | 83.8% → 84.9% | 35.4% → 35.2% |
| Finance | 80.3% → 82.8% | 25.6% → 28.8% |
| Energy | 40.9% → 42.9% | 15.9% → 16.2% |

On English packs, about 5 in 6 questions already show the model a gold page, so the 7/12 answer rate is mostly a verification and reasoning limit. Multi-page completeness is the weak point: 8 pages would show any gold page for 88–91%, at about 60% more prompt tokens per e2e answer. That needs a paid A/B (below).

### Answer coverage: recorded rejections, re-checked offline

| Held-out case | Rejected quote | Cause | Round 2 |
| --- | --- | --- | --- |
| pharma-15 (`CDER_SEND…__p5`) | "… IND NDA/BLA 49 151 46" | misread figure: the page says 493 | still refused (correct) |
| finance-0 (`jpmorgan_chase_2024__p41`) | "Third quarter 6,361 October 1,345 …" | row label and cells with other cells skipped, unmarked | accepted if marked: "Third quarter ... 6,361" (same row only) |
| finance-15 (`citigroup_2024__p108`) | "… driven by higher funding costs in …" | the dataset's text is scrambled; the model unscrambled it | still refused (correct) |
| finance-25 (`bank_of_america_2024__p16`) | "Widening regional conflicts... could result …" | faithful elision | accepted |
| finance-25, second quote | "… including responses by the U.S." | sentence punctuation | accepted since `269d4df` |

Two of the four remaining verification failures (finance-0 and finance-25) are faithful quotes that the old verifier could not express; the other three are correctly refused. Whether the model uses "..." as instructed needs the paid re-run below; the earlier replies were not recorded, so the full answers can't be replayed.

### Latency

| Stage (laptop dev smoke, proxy log) | Prompt tokens p50 | Completion tokens p50 | Latency p50 / max |
| --- | --- | --- | --- |
| Gold | 1,334 | 205 | 1.59 / 2.02 s |
| e2e | 2,688 | 236 | 1.57 / 2.50 s |
| CRAG | 696 | 165 | 1.09 / 1.33 s |

The `answer` field is the last 1–64 (median about 25) of about 200 output tokens; the rest is low-effort reasoning and quotes, at roughly 200 tokens/s. Streaming the answer after the quotes verify would save about 0.1–0.3 s, while an answer whose figure later fails could not be retracted. The verified single delta stays. The levers that matter:
- **Fewer corrections.** A rejected first reply doubles the time: held-out answers took 1.6–2.9 s at the first attempt and 3.6–5.7 s with a correction. The elision change removes two such corrections.
- **Reasoning effort.** Swift's routing A/B (DECISIONS, "Routing effort") measured minimal effort at p50 about 1.0 s against 1.3 s for low, with equal accuracy on routing. For grounded answers this needs a paid A/B before any change.
- **Prompt size.** Score fusion adds no tokens.

### Paid validation proposed (not run; no paid inference was authorised for round 2)

| Experiment | Questions | Estimated cost | Pass criterion |
| --- | --- | --- | --- |
| A. Round 2 adapter on the same 12 held-out picks, replies recorded | 12 | about $0.03 | answered ≥ 7/12 with 0 clearly wrong; finance-0 and finance-25 answered with "..." quotes |
| B. Reasoning effort minimal vs low, 24 new held-out picks (indices 1, 6, … of pharma and finance) | 24 × 2 | about $0.09 | minimal: answered and wrong counts no worse than low, total latency p50 at least 0.2 s lower |
| C. E2E pages 5 vs 8, same 24 picks | 24 × 2 | about $0.14 | 8 pages answer more with no more wrong answers; cost per answer within +60% |

Total at most about $0.26. Experiment A ran in round 3 (below; $0.024161, answered 8/12, 0 wrong). B and C were not run and are re-assessed there.

## Round 3: live answer validation and evidence selection (after `2357c9c`)

Authorised: a further $0.04 OpenRouter on the same shared ledger (ceiling $0.110828). Spent: $0.032752 in 22 calls. 0 Tavily, 0 Deepgram. The 12 picks below are regression questions that earlier rounds already inspected, so they are not independent evidence of generalisation. Grades are an agent's reading against the gold answer, not crb's judge.

### Experiment A (live; the round-1 picks through the adapter's HTTP `/answer` SSE path, replies recorded)

| | Round 1 (`f11262f`, first pass) | Round 2 code (`2357c9c`) |
| --- | --- | --- |
| Answered | 6/12 (7/12 after a separate re-run of the 5 failures) | **8/12** in one pass |
| Correct / partial / no answer / wrong | 4 / 2 / 6 / 0 (5 / 2 / 5 / 0 after the re-run) | **5 / 3 / 4 / 0** |
| Model calls (corrections) | 17 (5) | 16 (4) |
| Answer time p50 / mean / max | 2.83 / 2.97 / 5.30 s (in-process) | **2.01 / 2.55 / 5.29 s** (over loopback HTTP) |
| First SSE delta | same as total (one verified delta) | total minus 0–1 ms |
| Cost | $0.026284 ($0.00219 per question) | $0.024161 ($0.00201 per question) |

| Pick | Round 1 | Round 2 code | Gold page ranks (top 30) | Where it fails |
| --- | --- | --- | --- | --- |
| pharma-0 (year) | correct | correct | 1, 4 | — |
| pharma-5 (SEND categorical results) | correct | partial (misses the LBSTRESN issue) | 1, 3; 4 of 6 outside 30 | retrieval depth; sampling (the same page was available) |
| pharma-10 (biosimilar evidence tiers) | correct | correct | 1, 2, 3, 5 | — |
| pharma-15 (SEND growth) | no answer | no answer | 4, 5 | generation: the model misreads the chart's 493 as 49 both times; verification correct |
| pharma-20 (REMS portal) | correct | correct | 1 | — |
| pharma-25 (biosimilar approval steps) | partial | partial | best 20 (3 of 6 in the top 30) | retrieval: no gold page shown |
| finance-0 (JPM buyback) | no answer | no answer | 2, 3 | disputed gold: the model's "No, $10,674 million" matches the new $30 billion program's table (Q3 6,361 + Q4 4,313, $19,326 million left); the gold's "$18.841 billion" is the full year across two programs. Its "$15 billion" was not quoted or calculated, so it is refused correctly. |
| finance-5 (Level 3 derivative types) | partial (4 of 5 types) | correct (5 types) | 6, 9 | first reply cut off at the token cap (fixed below) |
| finance-10 (revenue and efficiency ratio) | no answer (answered on re-run) | correct ("14% … 77% to 71%") | 1, 21 | — |
| finance-15 (Citi net interest income) | no answer | no answer | 3, 26; 3 of 5 outside 30 | source: the dataset's page text is column-interleaved and the model "unscrambles" it; the retry was cut off at the token cap |
| finance-20 (BofA pension allocation) | no answer | no answer (honest abstention) | 19, 21 | retrieval: neighbours p148 and p151 were shown, the gold p147 and p150 were not |
| finance-25 (BofA geopolitical risk) | no answer | partial (impacts; says mitigations are not in the text) | best 8 (5 of 8 outside 30) | retrieval: four other banks' pages outranked BofA's |

### End-to-end against gold pages (live, 4 diagnostic `gold`-mode calls, $0.008591)

| Pick | e2e | With the gold pages | Origin |
| --- | --- | --- | --- |
| finance-25 | partial | answered with impacts and mitigations (models, capital planning, liquidity) | retrieval |
| pharma-5 | partial | answered, including the LBSTRESN misplacement | retrieval depth |
| finance-20 | no answer | refused twice: empty cells quoted as "0", then a figure whose quote was dropped | retrieval, then generation; both refusals correct |
| pharma-25 | partial | refused: one quote bridged a hard-wrapped sentence with "..." | retrieval, then **verification too strict**; fixed below, and the recorded reply now verifies offline ("…biosimilar to a reference product, has no clinically meaningful differences…, and is produced in a facility meeting standards…") |

Remaining failures by origin, across the 12 picks: retrieval or depth 4 (pharma-5, pharma-25, finance-20, finance-25); generation misreads 2 (pharma-15, plus finance-20 with gold pages); a scrambled source 1 (finance-15); disputed gold 1 (finance-0); verification too strict 1 (pharma-25 with gold pages, fixed). No answer was wrong.

### Verification changes (`4cccb4b`; offline replay of every recorded reply: 0 of 12 e2e outcomes change, 1 of 4 gold-page outcomes becomes answered)

1. **Token cap 700 → 1,200.** `max_tokens` includes reasoning. 7 of 50 held-out e2e calls reasoned for 488–672 tokens, and 3 were cut off (finance-5's first reply, finance-15's retry, one round-1 call). Typical reasoning does not grow with the cap: median about 110 tokens at 700 (e2e), 1,024 (Baseline 3+ `ask`) and 1,200 (six round-3 gold calls, 74–123 plus one at 329). A call that runs long now finishes instead of costing a correction.
2. **A text page listed as an image is ignored.** It was refused as `unknown_visual_evidence_id` (3 of 16 replies). It now adds no source and never grants pixel support. Pixel support is now derived from the images actually attached, not from the reply's list; before, a listed image disabled the figure and calculation checks.
3. **Elisions never skip a qualifier.** Besides negations, a skip may not hide a hedge, modal, bound or condition (may, could, would, if, only, about, approximately, up to, at least, less than, more than, estimated, expected, projected, subject to, …). Every skip in the 8 live elided quotes was table cells or a parenthetical ("principally due to …"), so none is refused.
4. **Hard-wrapped sentences.** A line without closing punctuation continues when the next starts in lower case. 37–40% of held-out pages wrap sentences mid-line. Table rows, and list items ending in ";" or ".", still never combine.

### Abbreviated-quote safety (item 3)

**Figures.** An elided quote supports only the figures in its verbatim pieces. Joining pieces never forms a new number (tested), and a skipped cell or figure supports nothing (tested).

**Qualifiers and conditions.** A skip cannot hide a negation or one of the qualifiers above. Words inside a piece must match exactly, so "up to 12%" can't become "12%" within a piece.

**Rows and items.** Every piece must lie on one row, sentence or list item, so a label can't pair with another row's value. Pieces must be in source order, and each skip is at most 400 characters.

**Not covered**, as before the elision change:
- A table cell's unit or year sits in the column header, not on the row. "Third quarter ... 6,361" doesn't carry "(in millions)".
- Only the answer's figures are checked, not its wording. A qualifier dropped from the answer itself isn't caught.

These are generation risks that exist with plain quotes too. A plain one-word quote such as "12%" could always support a figure.

### Multi-page evidence (offline, every held-out question; `evidence_selection.py`, `r3/evidence-selection.json`)

The "25–35%" figure is all gold pages shown over all questions (pharma 35.2%, finance 28.8%, energy 16.2%). Over questions with two or more gold pages it is 12.1%, 11.6% and 2.2%. Three things make full coverage out of reach:
- **Large gold sets:** median 5 gold pages per multi-page question (mean 5.4–6.3), as many as the whole context holds.
- **Weak recall:** 38%, 45% and 64% of those gold pages rank outside the top 30.
- **Little gain from depth:** ranks 6–8 hold only 4–9% of them.

81–90% of multi-page gold sets lie in one document.

Strategies after page_evidence's 8,000/24,000-character budget, as gold pages shown % / all gold shown on multi-page questions % / mean characters sent:

| Strategy | Pharma (364) | Finance (309) | Energy (308) |
| --- | --- | --- | --- |
| Top 5 (current) | 52.9 / 12.1 / 5.0k | 48.3 / 11.6 / 20.5k | 25.4 / 2.2 / 13.6k |
| Top 6 | 56.1 / 14.8 / 6.1k | 50.1 / 12.9 / 22.4k | 28.3 / 3.9 / 16.2k |
| Top 4 + neighbours of the top page (same page count as top 6) | 53.8 / 13.2 / 5.8k | 48.3 / 10.7 / 22.1k | 28.7 / 4.4 / 16.0k |
| Top 5 + neighbours of the top page | 57.1 / 16.3 / 6.8k | 50.4 / 13.3 / 22.9k | 30.2 / 4.4 / 18.4k |
| Top 8, budget-capped (adaptive: finance stops at 6.1 pages) | **60.6 / 17.9 / 8.1k** | **51.1 / 14.2 / 23.5k** | **30.6 / 5.6 / 20.7k** |
| Top 5, near-duplicate pages removed (word Jaccard ≥ 0.8) | 51.6 / 11.3 | 48.1 / 11.6 | 25.8 / 2.2 |
| Document focus (page + document RRF over the top 20) | 40.9 / 12.8 | 48.0 / 14.2 | 20.4 / 3.3 |
| Top page's document first | 52.4 / 15.2 | 48.8 / 13.7 | 26.7 / 3.3 |

**No selection change is committed.**
- **Removing near-duplicates** finds almost no duplicates and does no better.
- **Neighbouring pages** perform like the same number of extra ranked pages. Page ids are spec-defined (`<doc_id>__p<n>`), so they would be legitimate, but they are not better.
- **Document focus** raises complete coverage slightly but loses any-gold coverage on every pack. It would have helped finance-25 and lost elsewhere.
- **Depth is the only consistent gain:** +3 to +8 points of gold pages shown, or about 25% more e2e prompt tokens on finance (24k cap) and about 60% more on pharma and energy. The 24k cap already makes depth adaptive: short pharma pages get all 8, while long finance pages stop near 6.

Its effect on answers (distraction, corrections, latency) is unmeasured, so it remains Experiment C. In Experiment A, 8 pages would have added a gold page for 2 of 12 picks (finance-5 rank 6, finance-25 rank 8).

### Recommendations (not run)

| Experiment | Justified? | Design and cost |
| --- | --- | --- |
| C. Context depth, 5 vs 8 pages (24k cap) | **Yes, first.** Retrieval or depth is the largest failure origin (4 of the 7 imperfect picks), and depth is the only selection lever that measured consistently. | 24 new held-out picks (indices 1, 6, … 26 of pharma and finance), both arms, replies recorded: about $0.12–0.14. Adopt 8 if more questions are correct, none more are wrong, and cost per answer stays within +60%. |
| B. Reasoning effort, minimal vs low | **Yes, second.** Latency is dominated by corrections (4 of 16 calls) and by the 14% of calls that reason for 500+ tokens (finance-5: 5.3 s). Quote accuracy at minimal effort is the risk. | The same 24 picks: about $0.09. Adopt minimal only if answered and wrong are no worse and p50 drops by at least 0.2 s. |
| Alternative generator | **Not yet.** No answer was wrong, and only 2 of the remaining failures are misreads that a stronger model might fix. | Run it after B and C, on the same 24 picks, priced per model before approval. |

## SOTA screen for the demonstrated gaps

| Gap | Candidate | Label | Outcome |
| --- | --- | --- | --- |
| English page ranking (dense component weak) | Cross-encoder rerank (FastEmbed `TextCrossEncoder`, local, no provider calls) | measured (`rerank-*.json`) | **Rejected.** `Xenova/ms-marco-MiniLM-L-6-v2` over the top 30 pages (2,000 characters each): pharma nDCG@10 56.4 → 60.7, but 2.8 s p50 per question on the laptop (about 10 s on the Pi). Over the top 20 pages (1,000 characters each): pharma 56.3 → 58.1 at 1.24 s p50, but finance 49.3 → **39.6** at 1.9 s p50; the MS MARCO model misranks table-heavy pages. `jina-reranker-v1-tiny-en` was stopped after 12 min on 364 questions (about 1 GB RSS), already slower than MiniLM. |
| Hybrid fusion (round 2) | RRF k=60/10, weighted RRF, convex score fusion at weight 0.3–0.7, depth 30/100/300, with and without BGE's query instruction | measured (`diagnose-*.json`, `fusion-*.json`) | **Adopted:** convex 0.5, depth 100, instruction (+2.1 to +2.8 nDCG@10 on all three packs). Depth 300 adds 30–50 ms without a consistent gain. |
| Lexical representation (round 2) | FTS5 Porter stemming | measured (`lexical-*.json`) | Rejected: finance −1.3, pharma +0.8, energy +3.4 (cross-lingual only) |
| Dense representation (round 2) | Same BGE on markup-free text (table pipes and emphasis removed before embedding) | measured, finance (`embed/`) | Not adopted: dense 37.4 → 39.2, fused +1.1 on finance only (pharma and energy pages have almost no table markup), and it needs every existing index re-embedded, including the Pi's site corpus |
| Long-page truncation (round 2) | BGE over up to four 480-token windows per page, best window per page (markup-free) | measured, finance | Rejected: 2.2× the vectors (6,305 for 2,924 pages) and ingest, yet dense 37.4 and fused 51.3 against 39.2 and 53.5 for one window per page; later windows of long table pages add noise |
| Dense model (round 2) | snowflake-arctic-embed-xs (22M) and -s (33M), markup-free text | measured, finance | Not adopted: fused 53.1 (xs) and 53.4 (s) against 53.5 for BGE on the same text. Arctic-xs embeds about 2.3× faster than BGE-small (laptop), so it is the fallback if the Pi ingest-time gate fails; it would need a new Pi model asset and a re-embed. |
| Dense model, long context (round 2) | granite-embedding-small-english-r2 (8,192 tokens), jina-embeddings-v2-small-en (8,192) at 1,024 tokens | measured throughput (200 pages) | Rejected on ingest cost: 0.91 and 1.76 pages/s against 3.44 for BGE-small, a 2–4× longer Pi ingest that would exceed the 60 min limit for CS |
| Static embeddings (round 2) | Model2Vec potion-retrieval-32M (4,096 tokens) | measured, finance | Rejected: 60× faster than BGE (210–260 pages/s) but dense 30–31 against 37 and fused 49–50 against 52–53 |
| Late interaction (round 2) | answerai-colbert-small-v1 (33M, 96-dim token vectors); LightOn LateOn (0.6 GB) | read; throughput inferred from same-size encoders | Rejected: about 570 MB of float32 token vectors per 2.9k-page pack, held in memory for MaxSim, against the 2G adapter limit; re-encoding 30 candidates at query time would cost about 9 s on the laptop at 3.4 pages/s |
| Enrichment-augmented indexing (round 2) | LLM page summaries or contextual chunk prefixes (contextual retrieval, MIDR-style) | read | Not run: one model call per page (about 2,470 class pages at about 1,500 input and 150 output tokens, $1–1.5 at Flash Lite prices), which needs paid authorisation; captions already exist as an opt-in path |
| Remote embedding service (round 2) | Pi-initiated hosted embedder at ingest | read | Not adopted: adds a network dependency and paid calls during the scored ingest window for a dense component that moves the fused score by about 1 point |
| Same | Larger or multilingual embedders (bge-base, multilingual-e5-small, BGE-M3) | read | Not adopted: 3–15× BGE-small's ingest compute, against a Pi ingest already estimated at 23–32 min of the 60 min limit |
| Visual pages | ColPali / ColModernVBERT page embeddings | measured earlier (`SOTA.md`, Baseline 3+) | Rejected: 2.4 GiB RSS after one image; 26.7 s per image |
| Visual pages | Selective cloud captions (Baseline 3+ `visual_captions`) | measured earlier | Available but off. ViDoRe pages all have markdown, and captioning 2,470 class pages would spend the budget. Answers use the original page image when the question is visual or the markdown is under 200 characters. |
| Multi-page completeness | More e2e pages; near-duplicate removal; neighbouring pages; document-level fusion; adaptive (character-budget) depth | measured coverage, every held-out question (round 3, `r3/evidence-selection.json`); accuracy not measured | Not changed. Only depth gains consistently (+3 to +8 points of gold pages shown at 8 pages, budget-capped); multi-page gold sets (median 5 pages, 38–64% outside the top 30) bound full coverage. Paid A/B C recommended first. |
| Generator model | Alternatives to Gemini 3.1 Flash Lite | read | Not changed: no paid validation was authorised. The proposed A/B experiments use the current model; a generator comparison would reuse experiment A's 12 picks. |
| CRAG temporal and false premise | Swift research period checks (`research.period`, `dated`) as a hard filter | read | Not used as a filter; CRAG page dates are often absent. `query_time` and each page's last-modified date are given to the model instead. |
| Streaming | Release the answer while the model writes it | measured token split (proxy log, recorded answers) | Rejected: the answer field is about 25 of about 200 output tokens (0.1–0.3 s), and crb's answer cannot be retracted after a failed check. Fewer corrections (elided quotes) and reasoning effort (proposed A/B B) are the levers. |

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
# Protocol-only variant at $0: point the proxy at a loopback mock model (copy the laptop's ignored
# scratch/bench-readiness/mock_llm.py; run it with: python3 -I mock_llm.py 8791),
# e.g. CRB_UPSTREAM=http://127.0.0.1:8791 crb run --smoke --no-judge (label the result mock)

# 4. Official run, only after approval: needs `crb fetch` (1.2 GB) and the class judge key
export CRB_JUDGE_KEY=...      # from the teaching team
crb check && crb run          # default mode is --official; never --full
```

## Remaining gates (none verified)

| Gate | Pass criterion |
| --- | --- |
| Pi smoke | `crb check --smoke --no-judge` passes with 0 failures. `crb run --smoke --no-judge` gives 30/30 with 0 errors, and `proxy.jsonl` cost equals the adapter ledger. |
| Pi ingest time | Each class pack finishes (`complete: true, retrieval: hybrid`) inside 3,300 s. A deadline reply (`retrieval: lexical`) is a declared reduced configuration: keep it fixed for that run, record it, and report it with the results; `/health` lists each collection's mode. |
| Pi memory and thermals | Adapter under `MemoryMax=2G`; crb health shows no throttling during ingest. Swift's production services may need to stay idle during the run. |
| Official run | The approved budget is set as `ME4_BENCH_BUDGET_USD`; the class judge key is provided; `crb run` completes; the report is kept. |
| Keys and authorizations | The OpenRouter key is already in `pi-lan.env`. Still needed: an authorized system budget for the official run (about $1.4–1.9, above this task's $0.0908), the teaching team's `CRB_JUDGE_KEY` (judges about $1.90), and permission to download the 1.2 GB packs on the Pi. |

## Benchmark observations (reported separately; nothing was changed in crb)

1. **Dev CRAG pages don't exercise grounded answering.** Each dev page states "Fact: X." without the subject (dc-2 to dc-4), or contains no fact (dc-5). A system that answers only from page text abstains; a system that guesses scores. Suggestion: write the fact with its subject.
2. **Misleading `crb check` hint.** Without `--smoke`, `crb check` fails on a dev-only data folder ("Sample 'class-v1' not found"). Its hint, "run `crb fetch` (or `crb fetch --dev`)", does not help in the `--dev` case: the fix is `crb check --smoke`.
