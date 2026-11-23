# Handoff: fused retrieval and visual page descriptions

This handoff closes the architecture investigation. The decision is to keep the local core: native-first FTS5, selective Tesseract OCR, BGE-small, DuckDB and targeted native-PDF reading. Then add two things:

- reciprocal-rank fusion of FTS5 and BGE;
- an opt-in visual-description stage used **only as a retrieval hint**.

Managed stores, Gemini Embedding 2, local visual retrievers and HPC need no further research for this milestone. The reasons are in the ignored `scratch/architecture-challenge/report.md` and summarized in [DECISIONS.md](DECISIONS.md).

## Verified results

These are measured, from one run on the frozen synthetic 24-site tier: 125 files, 74.46 MiB, the unchanged 26 questions.

| Measure | Value |
| --- | --- |
| All evidence in the top 6 (22 answerable questions) | 19/22 for recorded OCR+BGE → 20/22 for live FTS5+BGE fusion → **22/22** for fusion plus descriptions |
| All evidence in the top 3 | 19 → 19 → **21**. The miss is the cross-document second source, at rank 6. |
| Textless visuals in the top 6 | 1/3 → 1/3 → **3/3**. Orange diamond at rank 1, Lark-79 at rank 2, pictogram at rank 1. |
| Regressions | None. No question lost rank. |
| Candidate locators valid (digest and ordinal) | 112/112. No derived ID ever reached a result list. |
| Answers judged correct with a valid original citation, 25 cases | 19/25 for fusion without descriptions (live control) → **22/25** with descriptions |
| Strict exact answers, 25 cases | 18/25 in both lanes |
| Same nine cases as the recorded baseline | Strict 6/9 recorded, 6/9 with descriptions. Right locator or abstention 7/9 recorded, 9/9 with descriptions. |
| Missing-fact abstentions | 3/3 in both lanes |
| Fused retrieval, warm | p50 10.0 ms, p95 **16.0 ms**, from 130 samples |
| Peak RSS | 447.9 MiB for ranking, including BGE and both indexes; 364.4 MiB for the description process |
| Added ingest time for 91 pages | About 70 s: 61 s of description calls at concurrency 8 (p50 4.6 s each), 8.6 s BGE encode, 0.4 s BGE start, 26 ms FTS5 insert |
| Provider cost | $0.064488 for 91 descriptions (109,948 prompt and 24,667 completion tokens, 0 errors), plus $0.026631 for 50 answers, so **$0.091119** in total |
| Counts against original pixels | Generator, pixel regions and description agree: 3 red circles, 3 green squares and 4 blue circles. |

## Remaining answer failures

These come from the descriptions lane, and each has a different cause.

1. **Visual counting (answer reasoning).** The pictogram question was answered "red circle", but the page shows three. Retrieval ranked the right page first, and the description and pixels both say three. Descriptions do not fix answer-time counting.
2. **Citation formatting.** The Cedar Hall exit value (C-4) was correct, but the model cited `lines 3–3` without the section name, so the locator did not resolve. The live control showed the same kind of failure on two other cases.
3. **Top-three cross-document selection.** The second source, which names Iona Bell, ranks sixth, but the answer path sends only the top three. Retrieval within six is correct.

## Projections (not measured)

- Near-GB packet: about 1,200 candidate pages, so about $0.85 and about 13 minutes of descriptions at concurrency 8. This is linear from 91 pages.
- Generality beyond 3 textless targets, real documents, degraded scans and large decks: unknown.

## Rules for any implementation

- **Descriptions are derived retrieval hints.** They are never quoted, cited, shown as evidence or sent to the answer model. A description hit maps back to its original page or slide row.
- **Textless pages need an original-page row** carrying the true path, locator and digest, with empty text, so that a hit resolves to the real page.
- **The answer path reads only original text and original pixels.** Every citation keeps passing the existing digest, locator and quote checks.
- **Page images leave the device.** Describing is opt-in, behind an explicit flag, and needs consent for real documents. Log usage and cost per call, use bounded concurrency, and allow at most one retry.

## Reproducing the experiment

Everything is under Git-ignored `scratch/` on this workstation. The fixture is regenerable from seeded generators, and its manifests pin the exact bytes.

| What | Where |
| --- | --- |
| Frozen tier, original evidence index (`ocr.sqlite`), vectors, manifest | `scratch/document-scale/site-24/` |
| Questions and gold labels | `scratch/document-scale/questions.json` |
| Fixture generator | `scratch/document-scale/fixture.py` (`protocol.md`) |
| The 91 visual candidates | `scratch/document-scale/site-24/extraction.json` → `visual_sources` |
| Experiment code | `scratch/visual-descriptions/run.py` (stages `describe`, `rank`, `answer`, `pixels`) and `summarize.py` |
| Environment | `scratch/visual-descriptions/env.sh`: the ingest-feasibility interpreter, plus retrieval-qualification site-packages and `src/` |
| Raw outputs and report | `descriptions.jsonl`, `events.jsonl`, `ranking.json`, `answers.jsonl`, `pixel-check.json`, `summary.json` and `report.md` in `scratch/visual-descriptions/` |

```bash
# From the ME4 root. describe and answer call OpenRouter (about $0.09 in total).
# Move the existing jsonl outputs aside first: describe and answer append to them and skip finished items.
. scratch/visual-descriptions/env.sh
$PY -W ignore scratch/visual-descriptions/run.py describe   # 91 descriptions, frozen prompt in run.py
$PY -W ignore scratch/visual-descriptions/run.py rank       # builds augmented.sqlite copy, scores 6 lanes
$PY -W ignore scratch/visual-descriptions/run.py answer     # existing answer path, aug_rrf and base_rrf
$PY -W ignore scratch/visual-descriptions/run.py pixels     # colour-region counts on original renders
python3 -I scratch/visual-descriptions/summarize.py
```

**How the fused ranking works:**

1. Take FTS5's top six and BGE's top six.
2. Map any description hit back to its original row and drop duplicates.
3. Fuse the two lists by reciprocal rank with k = 60, and keep the top six.

The answer step is the experiment's pixel-capable answer route (`scratch/document-scale/live.py`), not the production extractive `ask()`.

## Smallest safe production sequence

1. **FTS5+BGE fusion in `progressive.retrieve_dense`, local only. This is the first task.**
   - Replace the BGE-only top six with reciprocal-rank fusion (k = 60) of FTS5 `retrieve()` and the BGE top six, deduplicated by evidence ID.
   - Keep the FTS5-only path for indexes that are not yet ready.
   - Add focused tests in `tests/test_progressive_ingest.py`: fused order, deduplication, a cross-document case where FTS5 rescues the second source, and an unchanged abstention path.
   - Pass condition: the recorded rankings re-score to 20/22 within six on the 24-site tier.
2. **Derived rows in the schema.**
   - Add a separate derived-text table, or rows marked as derived, keyed to an original evidence ID.
   - Add original-page rows for textless visual pages.
   - Retrieval maps derived hits to originals. `verify()` must reject any quote taken from derived text.
3. **Opt-in description stage** in `progressive.ingest`, after OCR:
   - reuse `visual_pages()` selection and the frozen prompt;
   - checkpoint per source digest, like OCR;
   - bounded concurrency;
   - usage and cost logged;
   - progress reported in `status()`.
4. **Visual answers.**
   - The production `ask()` is text-extractive. Route a retrieved page that is visual or textless to the existing targeted native-PDF or pixel route, with exact page binding.
   - Address failures 1 and 2 here: require a count in the structured answer, and normalize locators against the retrieved rows.
5. **Answer-context depth.** For questions whose top six spans multiple files, consider sending up to six results (failure 3). Measure cost and latency before changing the default.
6. **Qualification** on fresh, blinded visuals and representative documents before making descriptions the default.
