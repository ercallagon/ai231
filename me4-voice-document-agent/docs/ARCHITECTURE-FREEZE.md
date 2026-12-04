# Swift ME4 architecture freeze review (historical snapshot)

> **Current release:** Swift 1.3.21 (`2e6b1df226e4`) is published and installed on the demonstration Pi. This document is a historical architecture and qualification review from `7b000b5100c355f3c1154deef7560781be478ed0` on `overnight-20261204`; its candidate/release status and gate table are not current. For current release scope, use [STATUS.md](STATUS.md) and [EVALUATION.md](EVALUATION.md). The architecture descriptions remain useful where they match the released source; verify any exact setting against the named release commit.

## Product and boundary

Swift is a full-duplex multimodal document agent. It accepts typed and spoken questions about PDF, presentation, word-processing, spreadsheet, CSV, Markdown, text, and image documents. Its Pi-hosted runtime combines streaming speech, interruption handling, local document indexing and retrieval, exact spreadsheet calculations, verified citations, optional visual answers, web research, local device actions, and durable background tasks. Language, speech, and public web search use configured services. Original documents and the SQLite index remain on the Pi.

The two user services are `me4-pi-lan` (dashboard, voice, routing, and foreground turns) and `me4-pi-lan-jobs` (durable background work). The laptop and phone are browser clients. The legacy thin-client package in `deploy/pi/README.md` is superseded and is not part of this runtime.

## Component responsibilities

| Component | Responsibility | Main implementation |
| --- | --- | --- |
| Dashboard and intake | Authenticated HTTPS/WebSocket, uploads, inventory and progress | `voice_server.py`, aiohttp, SQLite |
| Full-duplex voice | Streaming audio, wake/VAD gate, speech, echo cancellation, barge-in | Pipecat, Sherpa-ONNX, Silero, PipeWire, speech MCP |
| Document indexing | Native extraction, OCR, passages, table rows and vectors | PyMuPDF, python-pptx, Tesseract, FastEmbed/BGE, ONNX Runtime, SQLite FTS5 |
| Retrieval and answers | Deterministic fast paths, routing, evidence selection, citation and claim checks | `agent.py`, `index.py`, `cited.py`, `semantic.py`; OpenRouter for configured model calls |
| Structured table queries | Validated operations over typed indexed rows, exact values and source locators | SQLite query engine with Decimal arithmetic; no model-written SQL |
| Public research | Search snapshots, dates, source quotes and verified answers | Tavily and OpenRouter |
| Durable agent tasks | Queue, checkpoints, approvals, recovery, site and GitHub workflows | SQLite queue, LangGraph, LangChain `create_agent`, Chromium, official GitHub MCP |
| Local and optional services | Timers, alarms, weather, music, GPIO and allowlisted MCP tools | Python adapters and configured service APIs |

The authoritative module diagram and request flow are in [ARCHITECTURE.md](ARCHITECTURE.md). The complete capability inventory and evidence labels are in [CAPABILITIES.md](CAPABILITIES.md).

For spreadsheet calculations, the evaluator is bounded and fail-closed. It preserves formula provenance (`saved`, `computed`, `unavailable`), checks supported saved results against its own calculation, propagates known spreadsheet errors, and never treats an unsupported or missing value as zero. The agent stops when a required formula value is definitively unavailable, avoiding another model retry for a condition that cannot be resolved. A direct SQLite path handles only safe, unambiguous counts and scalar aggregates; filtered, grouped, or ambiguous questions retain the validated planner path. Citation locators remain tied to source file, sheet and row. The function set and boundaries are specified in [CONTEXT-ENGINEERING.md §15](CONTEXT-ENGINEERING.md#15-spreadsheet-and-word-documents).

## Prompts, context, and memory

Prompts live beside the code that validates their outputs. [PROMPT-REGISTRY.md](PROMPT-REGISTRY.md) records prompt text, schemas and content hashes; [CONTEXT-ENGINEERING.md](CONTEXT-ENGINEERING.md) records routes, configured limits, observations, history, retrieval, agent limits and unresolved findings. Git versions prompt changes; runtime traces do not currently attach a prompt version identifier.

The system uses structural controls around model output: strict response schemas, bounded tool exposure, verbatim quote checks, deterministic figure and source checks, and approvals bound to a plan digest. Retrieved documents, web pages, and tool results are treated as untrusted data. Models do not issue SQL or arbitrary shell commands.

Conversation state is retained for up to 12 turns, 24 hours and 500 conversations. A turn sends at most 3 recent turns with character truncation; document answers retrieve evidence again rather than carrying citations forward as memory. Durable task state and checkpoints use SQLite. Conversation summaries and token-based history compaction are absent. The 80,000-token agent budget covers agent model calls only; it is not a provider-enforced model limit.

## Token limits and context budgets

Configured output caps (`max_tokens`) and explicit character/count limits are enforced by the application or provider request. Provider context-window capacities are published model metadata, not application token limits. Several context budgets are advisory or absent:

- The agent's 80,000-token budget is checked by middleware for agent-model calls; it excludes calls made inside tools.
- The reported per-turn evidence/context budget is observational; it is not a dispatch-time token cap.
- Retrieved passages, web excerpts, history, and tool results have source-specific character or count bounds. They are not interchangeable with token limits.
- Provider-reported input tokens are compared after successful calls with 24,000-per-call and 60,000-per-turn thresholds. These are advisory telemetry: they do not reject or trim the request. There is no general pre-dispatch tokenizer or input trimming against those thresholds.

See [CONTEXT-ENGINEERING.md §4](CONTEXT-ENGINEERING.md#4-context-capacity-limits-and-consumption) for the configured values and observed token distributions as measured at its stated source revision. [PROMPT-REGISTRY.md](PROMPT-REGISTRY.md) contains the exact response limits expressed in prompts; prompt wording alone is not enforcement.

## Decision record and measured evidence

The architecture retains the router plus verified specialist paths, SQLite FTS5 with local BGE vectors, exact table plans over SQLite, Pipecat for speech, and LangChain/LangGraph for agent and durable tasks. DuckDB was not adopted: it is not a deployment dependency, while SQLite and Decimal meet the demonstrated table scale. The evidence and rejected alternatives are recorded in [DECISIONS.md](DECISIONS.md), [HISTORY.md](HISTORY.md), and [STATUS.md](STATUS.md).

Evidence must keep its category and workload attached:

| Evidence | Result | Interpretation |
| --- | --- | --- |
| Router, agent-only, and hybrid route comparison | Composite requests: 3/8 router, 7/8 agent loop, 8/8 hybrid (twice); single-intent set: 9/9 router and 6/9 agent-only | Small live A/B; supports the hybrid architecture for tested requests, not broad accuracy claims |
| WSL local mock, 12 runs per arm | Direct SQLite aggregation median 0.196 ms; planner path 50.912 ms with a simulated 50 ms delay; 12 planner requests avoided | Local mechanism and latency only; not live-provider or Pi latency |
| Synthetic spreadsheet workbook, independent hand-calculated oracle | Arithmetic, conditional aggregates, exact lookups, cross-sheet references, dates, conversions, ranks and error propagation matched the oracle | Functional qualification of bounded formulas; not equivalence with every spreadsheet product or formula |
| WSL length-ordered embedding batches | Matched 328-passage run: standalone embedding 61.0 s → 47.8 s; vector bytes identical. Earlier full-ingest run: BGE 65.5 s → 56.3 s and hybrid-ready 176.0 s → 169.2 s | Accepted in the current code; the full-ingest measurement predates final block alignment, the final code was not re-run end-to-end, and the Pi gain is unmeasured |
| Pi INT8 BGE cold-ingest screen, 64 MB medium corpus | One run per model: hybrid-ready 720.5 s FP16 vs 466.4 s INT8 (35% faster); retrieval was comparable, answers had 10/14 vs 11/14 expected keys | Optional artifact only; small one-run panel, full installation and default-model promotion not qualified; FP16 remains the default |
| Retrieval diversification screen, 160 held-out questions | Five-slot MMR retrieved 187/571 relevant pages vs 191/571 baseline; source-gated refill retrieved 196/571 and increased all-page coverage from 76 to 80 questions, but reduced the original six-question coverage from 12/38 to 10/38 | Neither strategy was promoted; mixed domain results and a small original panel |
| WSL end-to-end synthetic document probes | See dated record in [STATUS.md](STATUS.md) | Exploratory application checks; not a formal benchmark |
| Pi and browser measurements | Historical hardware-specific results are preserved in [STATUS.md](STATUS.md), [READINESS.md](READINESS.md), and `docs/evidence/` | Belong to the recorded release and hardware setup; they do not qualify this candidate |
| Class RAG benchmark | Official run is pending | Prior exploratory ViDoRe rounds are not official scores |

The dated logs, the [archived 2026-12-04 experiment notes](EXPERIMENT-ARCHIVE-2026-12-04.md), and [BENCHMARK.md](BENCHMARK.md) retain prior measurements and benchmark rounds. Raw owner data remains ignored under `scratch/`; do not copy private profiles, source documents, provider receipts, credentials, or raw logs into a release.

## Freeze and qualification procedure

The architecture is a freeze candidate only. Freeze means record and review the current design, not that all requirements are accepted. Reproduce qualification on the exact candidate commit:

1. Run the offline full test suite in a supported Python 3.13 Linux or WSL environment and retain the command, revision, counts, skips, duration, and egress-guard result.
2. Build the ARM64 code-only release bundle twice from the candidate and once from a fresh sparse checkout at the same commit. Compare archive SHA-256 values and every `SHA256SUMS` entry. A full wheel bundle needs the established pinned build tooling and package sources; this offline candidate run does not establish it.
3. Review the release archive file list, credential scan, dependency and model notices, and the exact release manifest. Do not commit model weights, local configuration, personal profiles, documents, credentials, or raw sensitive logs.
4. Complete the outstanding gates in [CONSOLIDATED-RELEASE-PLAN.md](CONSOLIDATED-RELEASE-PLAN.md) and [FINAL-ACCEPTANCE.md](FINAL-ACCEPTANCE.md): Pi cold ingest and rollback, physical full-duplex voice, live freshness and publication, authorized formal benchmark, and licensing decision.
5. At that historical checkpoint, publication and deployment had not yet been authorized. This candidate was local at the time of the review; the later installed and published 1.3.21 release is documented in [STATUS.md](STATUS.md).

The reproducible commands and platform support matrix are in [REPRODUCIBILITY.md](REPRODUCIBILITY.md). The established staging, rollback and publication procedure is [deploy/pi/UPGRADE.md](../deploy/pi/UPGRADE.md).
