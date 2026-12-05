# Engineering history: ME3 to Swift ME4

This is the index of what was built, measured, adopted and rejected, from ME3 to the current release candidate. Each entry gives the exact commit or tag, where it was measured, and the tracked record that holds the full detail. Nothing here is new measurement. Numbers are quoted from those records, and the same headline numbers are in machine-readable form in [evidence/results.json](evidence/results.json) and [evidence/history.json](evidence/history.json).

**Evidence labels** (the same as [evidence/README.md](evidence/README.md)):
- `pi`: the reference Raspberry Pi 5 (4 GB);
- `pi_replay`: Pi room recordings replayed through the code;
- `live`: real providers from the laptop (WSL2);
- `offline`: no provider calls;
- `official_benchmark`: not run yet.

A result is never promoted to a stronger label.

**Which record is authoritative:**

| Question | Record |
| --- | --- |
| What was decided, and why | [DECISIONS.md](DECISIONS.md) (newest first) |
| What was measured, dated, per stage | [STATUS.md](STATUS.md) (newest first, a running log) |
| Class RAG benchmark, Rounds 1–5, SOTA screen, official-run costs | [BENCHMARK.md](BENCHMARK.md) |
| Capabilities, tool catalog, ME3 parity | [CAPABILITIES.md](CAPABILITIES.md) |
| Current architecture and modules | [ARCHITECTURE.md](ARCHITECTURE.md) |
| Install, operation, surprise-document guide | [SETUP.md](SETUP.md), [../deploy/pi/UPGRADE.md](../deploy/pi/UPGRADE.md), [../deploy/pi/ACCEPTANCE.md](../deploy/pi/ACCEPTANCE.md) |
| What to do next | [HANDOVER.md](HANDOVER.md) |
| ME3 itself | `../../me3-voice-agent/README.md` and `docs/` (read-only, submitted for grading) |

## Timeline

| Stage | Dates | Revision or tag | Ran on | Headline | Record |
| --- | --- | --- | --- | --- | --- |
| ME3 (predecessor) | to 2026-11-21 | `me3-voice-agent/` on `main` | HPC, laptop; Pi startup only | Full-duplex voice agent; Pi acoustic path and class benchmark never qualified | [ME3](#me3) |
| ME4 submission checkpoint | 2026-11-23 | `16da5e5` (deployed), `dd6af80` (on `main`) | Pi | LAN dashboard, ZIP intake, cited answers, Pi USB push-to-talk | STATUS "Submission checkpoint" |
| Baseline 1 | 2026-11-24 to 25 | `55f81e1` (branch `codex/me4-agent-turn`) | laptop | Hand-written agent loop, custom voice host, shared turn router | STATUS 2026-11-24 sections |
| Baseline 2 | 2026-11-25 to 27 | `57e7ecf065f2` (fixes made on the Pi; framework work on branch `codex/me4-framework`) | **Pi (deployed; still running)** | Pipecat voice host, LangChain `create_agent`, LangGraph durable tasks | STATUS "Baseline 2 Pi deployment" |
| Baseline 3 | 2026-11-27 to 28 | `803ec889517f` / `2dbbb5c` (branch `codex/me4-baseline3`) | laptop | Progressive ingestion, side-table retrieval, code-only bundles | STATUS "Baseline 3 release qualification" |
| Baseline 3+ | 2026-11-28 | tag `me4-baseline3-plus-rc-e1bff4cbf355` | laptop | Selective visual captions, first-party research | STATUS "Baseline 3+ laptop development" |
| Benchmark Round 1 | 2026-11-28 | tag `me4-bench-readiness-rc-f11262f91413` | laptop | `bench_adapter.py`, crb dev smoke 30/30 | BENCHMARK "Readiness" |
| Round 2 | 2026-11-28 | tag `me4-bench-readiness-rc-f5211d82c3da` | laptop, offline | Convex fusion, held-out nDCG gains | BENCHMARK "Round 2" |
| Round 3 | 2026-11-28 | tag `me4-bench-readiness-rc-95789df6cbc1` | laptop, live | Answered 6/12 → 8/12, 0 wrong | BENCHMARK "Round 3" |
| Round 4 | 2026-11-28 | tag `me4-bench-readiness-rc-5544dbb4a8a7` | laptop, live | Production acceptance 7 → 12 of 14 correct | BENCHMARK "Round 4" |
| Round 5 | 2026-11-29 | tag `me4-bench-readiness-rc-62f409b6a91c` | laptop, live | 16 frozen cases: 11 correct, 1 correct abstention, 0 wrong | BENCHMARK "Round 5" |
| GitHub-first release workflow | 2026-11-29 | `8a90052` | laptop | Pi builds the bundle from a pushed tag; draft PR #1 | STATUS, UPGRADE.md |
| Capability completion | 2026-11-29 | tag `me4-capability-rc-e056bf9d0762` | laptop, offline | GitHub task, MCP services, `setup.py init`, ME3 parity, docs | STATUS "Capability completion" |
| Live GitHub qualification | 2026-11-29 | tag `me4-capability-rc-5e23e6106d7a` | laptop, live | 3 defects found and fixed; lifecycle verified except Pages | STATUS "Live GitHub qualification" |
| User-controlled lifecycle | 2026-11-29 | tag `me4-capability-rc-385dc8d9a765` | laptop, offline | stopped after boot, warm explicit start, full release on stop, boot opt-in, credential check | STATUS "User-controlled lifecycle release" |
| Standalone hands-free | 2026-11-29 | tag `me4-capability-rc-1549fb1d588d` | laptop, offline | an explicit start listens for "Hey Swift" with no browser; start modes handsfree, disarmed, text | STATUS "Standalone hands-free release" |
| Swift 1.0.0 | 2026-11-29 | tag `me4-capability-rc-153c8a96e48b` (**current release**) | laptop, offline; Pi staging | the `swift` command, one-step Pi setup, provisioned hands-free models | STATUS "Swift 1.0.0" |

Baselines 1–3 were preserved as branches. Baseline 1 and the pre-Baseline 2 state also exist on the Pi as `~/swift-me4-snapshots/20261126-133655-before-baseline2`.

## ME3

Sources: `me3-voice-agent/README.md`, `docs/REPORT.md` (evidence cutoff 2026-11-06), `docs/BENCHMARK.md`, `docs/Swift_ME3_Phases_1_to_6_Handoff_Final.md` (2026-11-18), and the ME3 column of [CAPABILITIES.md](CAPABILITIES.md). ME3 marks some of its own evidence as agent-reported, and that label is kept here.

- **Architecture, at the 2026-11-06 report.**
  - Pi 5 host: PipeWire capture, Sherpa "Hey Swift" keyword spotting and Silero VAD, a custom Session with Pipecat ingress.
  - Project-owned ASR and TTS stdio MCP servers. ASR was Groq Whisper large-v3-turbo; TTS was the university's Qwen3-TTS, which needed a Pi-side VPN.
  - An Onit task worker on Groq GPT-OSS 120B, plus a typed action executor (mock, Pi GPIO, Spotify) and a loopback dashboard.
- **Architecture, by the 2026-11-18 handoff.** It moved to Pipecat-native conversation, one LangGraph task runtime, Deepgram Nova-3 and Aura-2 behind the same project MCP servers, GPT-OSS-120B through OpenRouter, Tavily, and SQLite task state.
- **Tools.** 10 in total:
  - in conversation: `set_mock_light`, `read_mock_light`, `run_device_action`, `control_music`, `run_agent_task`;
  - in the Onit worker: `write_artifact`, `create_project_directory`, `tavily_search`, `github_repo_read`;
  - in the task runtime: `publish_github_branch`.
- **Measured (ME3's labels).**
  - TTS backend first byte: 0.33–1.17 s over 6 segments, 3 of 6 within the 0.6 s class target. These are backend measurements, not speaker output.
  - Direct Deepgram against the production MCP path: first byte 0.24 s against 1.14 s, completion 0.57× against 1.41× of the audio duration.
  - HPC GPT-OSS project tasks: median completion 5.30 s over 3 generations.
  - Warm TTS connection reuse after 12 s and 22 s idle passed.
- **Class full-duplex benchmark.**
  - Adapter `scripts/fdbench_entry.py` against upstream `9d7a824`; the launcher `--check` reported READY.
  - One live clip missed the 8 s answer window: the provider request got no response headers.
  - No valid complete run. The direct-feed rig has no per-trial activation or reset handshake, and ME3's 120 s engagement outlives the 6 s gap between trials.
- **Never measured in ME3.** Pi end-of-speech to audible response, Pi barge-in to physical silence, real-speaker WER, and physical ME2 outputs. Pi evidence was limited to locked install, mock startup, a silence replay and USB device detection.
- **What ME4 took from ME3.**
  - Kept: the speech MCP contract (open, append or pull, finish, cancel), Sherpa and Silero (the Pi-qualified 0.7/0.85 thresholds), the PipeWire WebRTC echo-canceller contract, the device and music functions, Tavily, and the site-to-Pages workflow.
  - Replaced: Onit, by LangChain/LangGraph; Groq and the university services, by OpenRouter Gemini 3.1 Flash Lite and Deepgram. See [CAPABILITIES.md](CAPABILITIES.md#integrations-kept-replaced-or-added-and-why).

## ME4 baselines

### Submission checkpoint (`16da5e5`, Pi)

Pi-hosted authenticated HTTPS dashboard with browser ZIP intake, progressive search, cited answers, Pi USB push-to-talk, web research and durable task status. Measured on the Pi:
- dashboard and worker active 8.36 s into boot;
- first push-to-talk reply PCM 4.32 s after Stop;
- a 2.69 MiB ZIP searchable in 3.23 s;
- on a 190 MiB archive, first verified citation 1.81 s after ingest start, and the run done in 7 min 19 s across a forced restart.

### Baseline 1 (`55f81e1`)

- **Design:** one shared turn router (direct, documents, data, web, combined, task, action, task status) with a hand-written agent loop. A custom voice host on the speech MCP servers. A SQLite jobs queue with hand-written step records.
- **Results:**
  - live typed acceptance 27/27 ($0.059);
  - multi-step 15/16;
  - live document intelligence 10/10;
  - durable task with `kill -9` 11/11 checks;
  - router p50 1.425 s;
  - longest silence inside a spoken reply 182 ms.

These figures come from the 2026-11-26 same-model A/B in STATUS, "Framework Baseline 2 qualification".

### Baseline 2 (`57e7ecf065f2`, deployed on the Pi 2026-11-26)

- **What changed.** Framework consolidation, cut over behind three switches that were then removed:
  - Pipecat 1.15 hosts voice: frames, interruption and unit-by-unit TTS;
  - LangChain v1 `create_agent` runs the agent route;
  - LangGraph's durable functional API runs tasks, with SqliteSaver and `interrupt()` approvals.

  Swift kept the wake and VAD gate, the speech MCP services, the router, the verification rules and the jobs queue.
- **Live A/B against Baseline 1:**
  - acceptance 27/27, with typed complete-answer p50 2.22 s against 2.35 s;
  - multi-step 14/16 against 15/16, with the remaining failures from the router's choice or the provider's refusal;
  - documents 10/10 and durable task 11/11 on both;
  - longest gap inside a reply 12 ms against 182 ms.
- **Pi measurements:**
  - boot to services 8 s;
  - dashboard PSS 359–361 MiB idle;
  - gate peak 758 MiB;
  - site build with Chromium 454 + 270 MiB;
  - armed CPU 8.3% + 3.7% for the echo canceller;
  - rollback 1.1 s;
  - SIGKILL resume, restart durability and approval reject all passed.
- **Failed on the Pi:** the 668 MiB, 1,553-file `site-360` archive published no native evidence within about 33 min. The dashboard cgroup sat at `memory.high` during ingest, and one HTTP 502 was not reproduced.
- **Deferred:** physical voice and AEC under load.

### Baseline 3 (`803ec889517f`, laptop)

These fixes target the Baseline 2 Pi failure. All are `offline` measurements on the laptop.
- Native publish of site-360: 547 s → 54.1 s. A side table replaced FTS5 UNINDEXED scans, which had cost 418 of the 547 s.
- Lexical p50: 784 → 87 ms.
- site-24 cold ingest: 1,561 → 128 s, with peak RSS 891 → 453 MiB, and Recall@6 unchanged at 19/22.
- Code-only bundles: 252 MiB → 0.6 MiB.
- Live router effort `minimal`: 32/32 correct against 31/32, p50 1.0 s against 1.3 s.
- Each import stage runs in its own systemd memory scope.

### Baseline 3+ (`e1bff4cbf355`, laptop)

- Opt-in selective visual captions, used as retrieval hints only. Unfamiliar textless visuals reach the top 3 in 4/4 cases against 0/4 (`live`), at $0.0052 for 8 images, and a re-run makes zero calls.
- First-party domain-restricted research.
- Knowledge-package reuse: 0.82 s for a fresh index.
- Earlier fusion-plus-descriptions result, synthetic 24-site tier: all evidence in the top 6 for 22/22 questions, and 22/25 answers correct. See [HANDOFF-visual-descriptions.md](HANDOFF-visual-descriptions.md).

## Class RAG benchmark, Rounds 1–5 (laptop; the official run has not been made)

Full tables, configurations and failure analyses: [BENCHMARK.md](BENCHMARK.md).

| Round | Change | Measured |
| --- | --- | --- |
| 1 | `bench_adapter.py` HTTP and SSE adapter, shared cumulative ledger | dev smoke 30/30, nDCG@10 81.7; held-out page nDCG@10 pharma, finance, energy 56.7 / 50.9 / 25.2 (BM25 55.9 / 53.1 / 16.4) |
| 2 | Convex fusion 0.5, depth 100, BGE query instruction | held-out nDCG@10 58.9 / 53.0 / 28.0; retrieval p50 118–157 ms |
| 3 | Verification corrections from live replies; multi-page evidence study | Experiment A, 12 held-out picks: answered 6/12 → 8/12, 0 wrong; p50 2.83 → 2.01 s |
| 4 | Planner sees every row label; adaptive pages for in-depth questions | production acceptance, 14 cases: 7/1/2/4 → 12/1/0/1 (correct/partial/incorrect/missing). Experiment C, 5 vs 8 pages: not adopted for the benchmark. |
| 5 | Fast routing, table rows and sections, chart pixels, an agreement path | 16 frozen cases: 11 correct, 1 correct abstention, 2 partial, 2 missing, 0 wrong; median 1.89 / 3.26 / 4.22 s for direct, in-depth and complex questions; $0.0236 |

OpenRouter spend: $0.304897 cumulative after Round 5, and $0.349264 after the live GitHub qualification, all in one ledger.

Expected official-run costs and resources: BENCHMARK "Expected official costs and resources". Pi commands: BENCHMARK "Pi setup, preflight and smoke".

## Capability completion and live GitHub qualification (2026-11-29)

- **Capability completion (`e056bf9`, `offline`).**
  - `github_task`: up to 10 planned operations from 15 kinds, with scope, verb and ownership checks and readback after every step.
  - Selective GitHub MCP reads: 4–10 of 22 tools per question, against 77 in the official server.
  - Optional MCP services, with Home Assistant as the example.
  - ME3 regressions restored: named Spotify songs, the local time zone and the Spotify sign-in.
  - `setup.py init` for a fresh Pi.
  - Suite: 428 passed, 1 skipped.
- **Live GitHub qualification (`5e23e61`, `live`, $0.044367).** Three defects found and fixed: web search offered without a key; a new repository name taken as an existing repository; follow-ups losing a repository whose build stopped after the push. Then verified on a disposable repository:
  - public and private reads;
  - one-instruction create, generate, test and push;
  - an approved edit;
  - a contextual issue, rename and release with no intermediate approval;
  - deletion behind one approval.

  GitHub Pages was refused (HTTP 403, the token lacks `pages=write`). Suite: 431 passed, 1 skipped. Details: [evidence/live-github-qualification.json](evidence/live-github-qualification.json).


## User-controlled lifecycle (2026-11-29, `385dc8d`, `offline`)

The owner redefined the Pi as a shared development device. Swift is now stopped after boot. Install and upgrade never enable or start it, and an upgrade removes the boot links that Baseline 2's setup created. `setup.py start` warms speech, retrieval, MCP and audio checks before systemd's `READY=1`, and `stop` releases every Swift process and device. Boot start is opt-in (`boot on`). A start no longer resumes an unfinished import by itself, and `setup.py credentials` verifies the stored keys for free. Owner's Baseline 2 observation: 197% CPU, 22.3% RAM, 65.3 °C and 6,432 RPM while running; 46.6 °C after stopping. Its cause is still to be measured on the Pi. Details: DECISIONS "User-controlled lifecycle".

## Decisions by area

Each row of [DECISIONS.md](DECISIONS.md) names its evidence. The current choices are:

| Area | Current choice | Main alternatives rejected or deferred (record) |
| --- | --- | --- |
| Voice | Pipecat 1.15 host; Sherpa KWS + Silero gate (0.7 open, 0.85 barge on AEC input); PipeWire WebRTC AEC; project speech MCP over Deepgram Nova-3 and Aura-2 | Pipecat's wake strategy (needs cloud ASR while idle). Smart Turn v3.2 deferred: no premature endpoints in 7 room turns. A spoken acknowledgement was measured live (p50 2.95 s), then removed. Incremental LLM→TTS was not promoted. (DECISIONS; STATUS "Incremental LLM→TTS", "Framework Baseline 2") |
| Agent and orchestration | Router plus verified pipelines as the fast path; LangChain `create_agent` on LangGraph for the agent route; LangGraph durable tasks over the SQLite jobs queue | Onit (55k lines, Python 3.10–3.12 only, no checkpointing or cancellation) and Deep Agents (STATUS "Architecture qualification"). DBOS on SQLite passed the durability trial but added a framework without exactly-once external effects (local `scratch/architecture-review.md`, `scratch/durability-feasibility/`). Temporal and Hermes were shortlisted only. OpenAI Agents SDK and Strands were paper-screened in the 2026-11-25 framework plan, which is not tracked. The agent loop alone, without the router, scored 6/9 and 7/8 against the hybrid's 9/9 and 8/8. LangGraph for the documents path would add latency (BENCHMARK Round 4). |
| Model | Gemini 3.1 Flash Lite via OpenRouter, provider-pinned (AI Studio, then Vertex), no custom retries; router at `minimal` reasoning | A stronger generator: not run, because failures were retrieval and routing (BENCHMARK Rounds 4–5) |
| Retrieval | Pi-native FTS5 + BGE-small int8 (convex fusion 0.5, depth 100), selective Tesseract OCR, progressive publishing; exact tables through a validated plan with Decimal (no model SQL) | Cross-encoder rerank (+4 nDCG at 2.8 s p50 per question), Porter stemming, arctic, granite, jina, Model2Vec, ColBERT, ColPali/ColModernVBERT (2.4 GiB, 26.7 s per image), larger embedders, LLM page summaries (paid), managed stores and Gemini Embedding 2, DuckDB (BENCHMARK "SOTA screen"; HANDOFF-visual-descriptions; DECISIONS "Office formats") |
| Visual | Original-pixel answers behind `ME4_VISUAL_ANSWERS=1`; opt-in, budgeted captions as retrieval hints only | Local visual retrievers (memory and time on the Pi) |
| MCP | Official `github-mcp-server` v2.1.0 (handshake `mode="legacy"`), 22-tool read allowlist, writes where a tool exists, REST for Pages and readback; optional config-driven MCP services | Offering all 77 tools (89.8k schema characters) (evidence/mcp-tool-selection.json). fastmcp's default `auto` handshake timed out on the Pi (DECISIONS "Official GitHub MCP handshake"). |
| GitHub authority | One structured plan, deterministic checks, a typed signed-in instruction authorizes its own ordinary steps, deletion always approved | An open-ended agent with write tools (DECISIONS "Capability completion") |
| Deployment | Two systemd user services on the Pi; `setup.py init / install / check / rollback`; hashed aarch64 wheel lock; GitHub-first tags; code-only bundles on the deployed requirements | Laptop-to-Pi source copy (replaced by GitHub tags); laptop backend (the Pi owns the runtime) (DECISIONS "Pi deployment", "Standalone execution placement") |

## Evidence that cannot be recovered or was never measured

- **Lost when the laptop's `/tmp` was cleared (2026-11-25; recorded in the local framework plan, not tracked):**
  - the original Baseline 1 worktree and Python environment;
  - the Silero and wake fixtures;
  - the laptop copies of the room recordings and AEC scenes.

  The room recordings and AEC scenes were later re-copied read-only from the Pi to `scratch/voice-ab/recordings/`, with a 113-entry SHA-256 manifest. Results recorded before then stay in STATUS as written.
- **ME3:** no Pi acoustic latency, barge-in to physical silence, real-speaker WER or complete class benchmark run exists. See the [ME3](#me3) section.
- **Pi measurements after Baseline 2:** none. Every later candidate is laptop-qualified only, because the Pi was unreachable on 2026-11-28 and 29.
- **Raspberry Pi 4:** never tested.
- **Official class benchmark:** not run.
- **Live:** GitHub Pages enablement (token permission), merged pull requests, collaborator repositories, voice-originated GitHub tasks, Home Assistant, Spotify and the GPIO LED and display.

Raw run files (JSONL replies, logs, ledgers, recordings) stay local, because they quote test documents and provider records. The local manifest `scratch/EVIDENCE-MANIFEST.md` (ignored) lists each folder, its purpose and its size.

## Swift ME4 v1.3.23 academic milestone

Swift v1.3.23 brings together Raspberry Pi 5 voice and dashboard interaction, cited document retrieval, verified spreadsheet calculations, and durable public research and GitHub workflows. The installed acceptance covered authenticated HTTPS, contextual analytics, JSON and compact tabular PDF delivery, and commit-pinned GitHub read-back. It used transcript injection and simulated interruption for voice-path checks. Timer requests were recorded, but expiry did not fire in two installed checks. [Evaluation and evidence](EVALUATION.md#swift-1323-installed-acceptance)

The installed code is `fb0f15d1e91b6d1a36de7ab8f0623ff4f6381128`. The tag and bundle checksums are recorded in the release manifest. Swift 1.3.22 is the protected rollback. The academic overview summarizes the architecture and separates historical benchmark measurements from installed acceptance. [Release manifest](../deploy/pi/release.json) · [Reproduction guide](REPRODUCIBILITY.md) · [Technical overview (PDF)](presentation/Swift-ME4-Technical-Overview.pdf)
