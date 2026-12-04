# Archived experiment notes (2026-12-04)

These dated WSL and Pi experiment records were moved out of the current status log during documentation consolidation. They preserve the original sample sizes, measurements, costs, decisions and limitations from commit `7b000b5100c355f3c1154deef7560781be478ed0`. Treat them as historical evidence for those exact revisions and workloads. The Pages authorization text in the Pi hybrid section is superseded by the corrected account in [FINAL-ACCEPTANCE.md](FINAL-ACCEPTANCE.md) and [STATUS.md](STATUS.md). Raw traces are not included.

## Conversational responsiveness: bounded provider calls and less waiting (2026-12-04, WSL)

**Slow routing.** The 31.98 s `swift_route` call passed a 30 s socket timeout because that timeout restarts on every byte. Across 318 saved routing calls p50 was 1.1 s, p99 2.1 s, max 3.7 s. Every provider attempt now has a total deadline that shuts its socket: routing 6 s, then one fresh attempt of 8 s; other completions up to 2,048 tokens 20 s then 25 s; agent steps 20 s then 30 s; long writing 120 s, never repeated. Only a timeout is repeated; a stream that has delivered text is not. If routing stays slow, local evidence rules decide, else Swift says the model is slow. A fully silent provider can now take 45–50 s to fail on non-routing calls (30–45 s before). An abandoned attempt may still be billed. User interruption does not abort an in-flight call. Verified with a local mock server only; no live call was slow enough to trigger it.

**Less waiting.** One agent step's document searches run side by side (4 at most; visual questions stay serial), an answered search is not repeated within a turn, a build command naming its evidence skips the routing call, and "slide 2 of file.pptx" is no longer refused as an unverified figure.

**Live checks** (synthetic Harbourline documents, local progressive index, one run each):

| Case | Result |
| --- | --- |
| Four searches, serial then side by side | 6.95 s → 1.86 s, four calls each, all answered |
| Document question / follow-up | 1.28 s / 2.72 s, correct, cited |
| Two-part document question | 2.45 s, both figures, 2 sources |
| Conversation | 1.20 s, direct |
| Web research | 4.22 s, cited; its "Python 3.14.7" is probably stale (a Pi run the same day found 3.15.2) |
| Build from documents, before the figure fix | 11.41 s, abstained `repeated_refusal` |
| Same, after | 6.05 s, task queued, publish false, no routing call |

The previous code on the build request made a routing call (1.7 s), hit the same figure refusal once, and was stopped at 8.4 s by a harness error (jobs database not initialised), so there is no matched end-to-end baseline.

**Tests.** Full suite on the final code: 673 passed, 60 skipped. GitHub was covered offline only.

**Spend** $0.0184 of $0.02 (29 calls, all priced), plus one Tavily search.

## INT8 BGE integrated as an opt-in model; matched Pi cold ingestion (2026-12-04)

**Integrated (`2c1aa3f`).** `deploy/pi/build_int8_bge.py` rebuilds the qualified file byte for byte (`f542c865…`) from the pinned FP16 weights (onnx 1.23.2, onnxruntime 1.32.0, WSL). `setup.py install --int8-model FILE` verifies it into `bge-int8` beside the FP16 folder. Indexes already fingerprint their model; queries now load whichever of the two folders built the index, and extending an index with the other model is still refused. New uploads under INT8 reuse neither vectors nor OCR from FP16 indexes. `spend.py` reads both cost shapes and charges the reservation for any unpriced answer.

**Matched cold ingestion** (Pi 5, 11 files of the medium corpus, 64 MB, production ingest scope MemoryHigh 1G / 1536M, installed release `626425f` ingest code, one run each, FP16 first):

| Measure | FP16 | INT8 |
| --- | --- | --- |
| First searchable | 2.0 s | 2.0 s |
| First vectors | 12.6 s | 8.0 s |
| Half of vectors | 304.7 s | 199.9 s |
| Hybrid ready | 720.5 s (600.6 + 119.9 resumed) | 466.4 s |
| Peak PSS / cgroup peak | 1,077 / 1,025 MiB | 1,078 / 1,026 MiB |
| Temperature start / max | 50.2 / 73.8 °C | 54.0 / 72.7 °C |
| Passages / vectors / pages examined / OCR attempts | 2,998 / 998 / 840 / 268 | same |

Hybrid ready improved **35%**. The FP16 run hit the harness's 600 s unit limit at 938/998 vectors and was resumed; against the unfinished 600.6 s alone the lower bound is 22%. No throttling or OOM. Both sat at MemoryHigh (INT8: 441 `high` events; FP16's first segment recorded none because the unit was stopped). INT8 BGE stage 293 s, OCR 166 s.

**Retrieval** (both indexes queried on the Pi with the candidate code configured for `bge-int8`, so FP16 resolved through the sibling): 22 saved questions: all expected keys in the evidence for 19 each, 33/38 keys, MRR 0.797 each. 12 fresh paraphrases: 11/12 each, MRR 0.639 FP16 vs 0.583 INT8 (two Pro Git probes rank 1→2 and 3→6, both still retrieved). Same evidence set on 24/34.

**Answers** (14 paired questions, installed profile, web recovery off): all expected keys in the answer FP16 10/14, INT8 11/14; all keys in cited quotes from the expected file 11/14 each. The one INT8-only miss (a $400-expense paraphrase) stated the figure in 2 of 4 attempts under both models. Both miss the housing summary question.

**Not done.** No production deploy; the full `install --int8-model` path was not run on the Pi (the verification function was, with real pins); one run per model; the full 104 MB and 514 MB tiers were not re-timed; full regression suite not run. Production FP16 model, demo index and release unchanged; temporary Pi files removed.

**Spend** $0.0090 of $0.02 (34 answers, all priced; provider key delta $0.0080).

## Pi INT8 BGE experiment (2026-12-04, Pi 5, isolated; production unchanged)

**Candidate.** Per-channel, MatMul-only dynamic INT8 of the deployed BGE weights (via FP32), `model_optimized.onnx` sha256 `f542c865…`, ignored `scratch/ingest-perf/pi-screen/int8pc/`.

**Pi embedding screen** (installed runtime, same 328 passages, 3 threads, length-sorted batches of 16, memory-limited user scope, one run per model):

| Model | Seconds | Vectors/s | Peak RSS | Temperature start → max |
| --- | --- | --- | --- | --- |
| Production FP16 | 74.6 | 4.39 | 864 MiB | 46 → 65 °C |
| INT8 | 41.1 | 7.99 (1.82×) | 876 MiB | 55 → 69 °C |

No throttling. INT8 cosine to production on the Pi: min 0.985, mean 0.997 (x86 gave 0.967/0.987, so WSL understates both speed and fidelity).

**Retrieval gate** (installed release `626425f`, isolated indexes, 70 vectors, the saved Marrowfen/Astronomy replay with the Hale/Palomar paraphrase, `tide` scorer fixed, plus 6 fresh paraphrases; checked at each 16-vector milestone): gold ranks identical for both models. 12/13 present in the final top six; both miss the page 204 mirror-size probe.

**End-to-end answers** (installed profile, web recovery off): both 13/13 correct by token check. Strict gold-citation match: production 12/13, INT8 10/13. The two extra misses (generators; Palomar) had the same top-six pages (one distractor differs for generators). Repeats showed the same citation variation in both models: the field log quote alone states 10 and 12, and Palomar cites pages 206/210 with page 209 only sometimes; some Palomar repeats returned no sources in both.

**Projection, not measured.** On the overnight large tier (3,121 s; 4,899 new vectors; all vectors at 2,945 s), if embedding is 2,000–2,450 s, 1.82× saves about 900–1,100 s (roughly 30–35%). Mixed-length screen speedup may not hold on full 512-token pages.

**Decision: INT8 qualifies for adoption; not yet integrated or deployed.** Adoption needs: a reproducible pinned model artifact in `deploy/pi/setup.py`, a model-space change that re-embeds existing indexes (including the demo index; FP16 and INT8 vectors must not mix), x86-built packaged indexes handled, a measured full ingest on the Pi (time and peak memory), and the wider question panel. FP16 stays the production model and rollback.

**Spend.** Ceiling $0.02 **likely exceeded**: the harness summed only one of two usage shapes (recorded $0.0152). Provider daily usage less today's other ledger entries gives $0.0379 (laptop and Pi share one key), an upper bound if nothing else used the key.

## Pi hybrid indexing: model precision finding and length-bucketing revert (2026-12-04, WSL, $0)

**Finding.** The deployed BGE artifact (`model_optimized.onnx`, sha256 `51f1bd0a…`, pinned in `deploy/pi/setup.py`) stores **FP16** weights (149 FP16 initializers, float `MatMul`/`Attention`, no integer kernels). Earlier notes calling it "ONNX int8" are wrong. On x86 the runtime pays casts (an FP32 copy of the same weights is 1.06× faster with identical vectors). On the Pi's Cortex-A76, FP16 may run natively or through casts; only a Pi run can say.

**INT8 screen (WSL, 328 matched passages, three threads, length-sorted batches).**

| Model | Embedding | Speed | Cosine to production min / mean |
| --- | --- | --- | --- |
| Production FP16 | 41.2 s | 1.00× | 1 / 1 |
| Same weights FP32 | 39.0 s | 1.06× | 1.0000 / 1.00000 |
| Dynamic INT8, default (incl. QAttention) | 33.8 s | 1.22× | 0.866 / 0.972 (rejected) |
| Dynamic INT8, per-channel, MatMul only | 31.9 s | 1.29× | 0.967 / 0.987 |

Held-out-sentence proxy (167 queries, dense only): FP16 R@1 0.323, R@6 0.557, MRR 0.443; per-channel INT8 0.317, 0.587, 0.436; 88% top-6 overlap. Not lossless, and below the 20–30% target on x86. Not adopted; it needs the Pi screen and the held-out paraphrase gate that rejected Arctic.

**Length bucketing (`7623e7d`) reverted.** Full matched ingest, production CLI:

| Run | Hybrid ready | BGE stage | Half vectors | Peak PSS |
| --- | --- | --- | --- | --- |
| Baseline (`87a6252`) | 176.0 / 184.8 s | 65.5 / 67.4 s | 46.0 / 49.4 s | 1,116 / 1,103 MiB |
| Ascending length in 256 blocks (`7623e7d`) | 170.9 s | 57.6 s | 46.2 s | 1,262 MiB |
| Descending length (memory test) | 194.3 s | 77.8 s | 85.1 s | 1,114 MiB |

Bucketing saves 3–8% of hybrid time for about +150 MiB peak memory, reproduced twice. The large Pi run already peaked at 1,750 MiB against a 2 GiB gate, so the trade is not accepted. First searchable was unchanged (1.5–1.8 s). Vectors were byte-identical in every ordering.

**Pi screen prepared (not run).** Ignored `scratch/ingest-perf/pi-screen/` holds the 328 passages, the per-channel INT8 model, `screen.py` (vectors/s, peak RSS, saved vectors) and `compare.py`. It needs no new dependencies on the Pi.
