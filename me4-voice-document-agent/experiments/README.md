# Experiments

These are reproducible measurement scripts. Each one states its usage in its docstring. Results are recorded in [docs/BENCHMARK.md](../docs/BENCHMARK.md) and [docs/STATUS.md](../docs/STATUS.md), and the curated numbers are in [docs/evidence/](../docs/evidence/).

Run every script with `PYTHONPATH=src` from `me4-voice-document-agent/`. Scripts that score retrieval use the class benchmark's own metric code: set `CRB_ROOT` to a checkout of `me4-rag-bench` (default `../me4-rag-bench`).

| Script | What it measures | Provider calls | Used in |
| --- | --- | --- | --- |
| `mcp_tool_selection.py` | Tool-schema size per turn: the official GitHub MCP server's tools against Swift's per-request selection | none | [evidence/mcp-tool-selection.json](../docs/evidence/mcp-tool-selection.json) |
| `benchmark/heldout_pack.py` | Builds a held-out ViDoRe V3 pack (never the class packs `vidore_v3_hr` or `vidore_v3_computer_science`) in crb's layout | none (public dataset download) | Rounds 1–5 |
| `benchmark/diagnose.py` | Candidate recall at depth, query instruction, fusion and truncation on stored BGE vectors | none | Round 2 |
| `benchmark/diagnose_lexical.py` | FTS5 unicode61 against Porter stemming, and their fusion | none | Round 2 |
| `benchmark/fusion_variants.py` | RRF, weighted RRF and convex fusion through the adapter's `ranked_pages` | none | Round 2 (convex 0.5 adopted) |
| `benchmark/embed_screen.py` | Dense model and representation screen (arctic, granite, jina, Model2Vec, markup-free text) | none | Round 2 |
| `benchmark/rerank_test.py` | Local cross-encoder reranking of the top 30 pages | none | SOTA screen (rejected on latency) |
| `benchmark/evidence_selection.py` | Which pages reach the answer call under each selection rule | none | Round 3 |
| `benchmark/experiment_a.py` | Live end-to-end answers through the adapter's HTTP SSE path; `--mode gold` | **paid**, admitted by the shared ledger | Round 3 |
| `benchmark/experiment_c.py` | Live 5 against 8 evidence pages, paired, arm order alternating | **paid**, admitted by the shared ledger | Round 4 |
| `benchmark/replay.py` | Offline re-verification of recorded model replies (`ME4_BENCH_REPLIES`) | none | Rounds 3–5 |
| `benchmark/mock_llm.py` | A **mock** OpenAI-compatible model on loopback, for $0 protocol checks; label its results mock | none | crb smoke without spend |

**Live acceptance.** The frozen live acceptance sets run through `python -m me4_voice.acceptance`, which needs the opt-in `--authorized` flag and has hard caps. The benchmark adapter is `python -m me4_voice.bench_adapter`. Both are tracked in `src/`.

**Before any paid run:**
- set `ME4_BENCH_LEDGER` to the shared ledger, and `ME4_BENCH_BUDGET_USD` to the approved cumulative ceiling;
- each call is admitted only while spent plus the reserve stays within that ceiling.

**Code compatibility.** The `benchmark/` scripts were run at the round revisions named in BENCHMARK.md, and are copied here unchanged except that the `crb` path and model cache now come from `CRB_ROOT` and `ME4_EMBEDDER_CACHE`. They were not re-run at the current release, so a later API change may need a small adjustment.
