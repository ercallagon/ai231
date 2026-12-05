# Swift: A Full-Duplex Multimodal Document Agent

Swift is a full-duplex multimodal document agent designed for a Raspberry Pi 5. It answers document questions with verified citations, performs structured spreadsheet calculations, researches public sources, controls configured devices, and runs durable site and GitHub tasks. Documents and task state remain on the Pi; an authenticated dashboard is available to a laptop or phone on the LAN.

**Demonstration release:** Swift 1.3.23 is installed on the Raspberry Pi 5 at code revision `fb0f15d1e91b`. Installed checks covered authenticated HTTPS, transcript-driven analytics, authenticated JSON and PDF, and live GitHub read-back. The 1.3.22 rollback is available. [Release tag](https://github.com/ercallagon/ai231/tree/me4-capability-rc-fb0f15d1e91b) · [Evaluation](docs/EVALUATION.md#swift-1323-installed-acceptance)

This repository continues the [`ai231`](https://github.com/ercallagon/ai231) project and preserves earlier ME submissions. Swift ME4 is the current ME4 implementation. See [capabilities and evidence](docs/CAPABILITIES.md) and the [evaluation report](docs/EVALUATION.md) for evidence by release and test type. [Technical overview (PDF)](docs/presentation/Swift-ME4-Technical-Overview.pdf)

## What it does

- **Conversation.**
  - Typed, push-to-talk, or hands-free "Hey Swift" with full-duplex barge-in on echo-cancelled audio.
  - Streaming speech recognition and synthesis through Swift's own speech MCP servers.
  - Multi-turn context.
- **Documents.**
  - Upload a ZIP of PDF, PPTX, DOCX, XLSX, CSV, Markdown, TXT or photos.
  - Indexing is progressive (native text first, then OCR and BGE embeddings), and answers cite the original file, page or row, with each quote verified.
  - Exact table calculations with CSV, XLSX, JSON and compact tabular PDF exports. Verified local Markdown reports are also supported.
  - Optional visual answers from the original pixels.
- **Web research.** Tavily results, with quotes verified against the fetched page, publisher dates and a preference for first-party sources.
- **Everyday actions.** Time, weather, timers, alarms, reminders, the RGB LED and display, Spotify (a named song or playlist, pause, skip, volume), and any smart home exposed through MCP (Home Assistant's official MCP server).
- **Apps and GitHub.**
  - "Build and publish a page that …" generates a site, tests it in sandboxed Chromium, then publishes it to GitHub Pages and verifies it.
  - "Rename it and publish a v1.0 release" or "open a pull request and merge it" runs as one durable GitHub task. Every step is checked against your words and read back from GitHub.
  - Repository research uses the official GitHub MCP server.
- **Durable tasks.** Background work survives restarts and crashes. You can ask "how is it going?", continue, or stop. Clear Finished Tasks moves completed and other terminal records to Archived with their artifacts and logs.

The full ME3-to-ME4 comparison, the tool and MCP catalog, and the evidence for each row are in [docs/CAPABILITIES.md](docs/CAPABILITIES.md).

## Architecture

Two user services on the Pi:
- `me4-pi-lan` runs the HTTPS dashboard, the Pipecat voice pipeline, the router, and the LangChain agent on LangGraph.
- `me4-pi-lan-jobs` runs the LangGraph task worker over a SQLite queue.

Documents, indexes and task state stay on the Pi. SQLite FTS5 supports lexical retrieval and typed table rows; validated table plans execute through SQLite with Decimal arithmetic and source locators. The model does not write SQL. Diagram and module map: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The architecture-freeze assessment is in [docs/ARCHITECTURE-FREEZE.md](docs/ARCHITECTURE-FREEZE.md).

## Supported formats and generated artifacts

| Direction | Formats | Notes |
| --- | --- | --- |
| Document intake | PDF, PPTX, DOCX, XLSX, CSV, Markdown, TXT, images | PDFs and office documents use native extraction first, then bounded OCR or visual analysis where selected. Tables preserve source locators. |
| Generated outputs | CSV, XLSX, JSON, compact single-page tabular PDF, Markdown, HTML and text-based site assets | JSON and PDF export verified tabular results. DOCX and PNG generation remain deferred. |

## Models and tools

| Role | Configured component |
| --- | --- |
| Inference gateway | OpenRouter |
| Routing and general structured calls | `google/gemini-3.1-flash-lite` through Google AI Studio, with Google Vertex routing available through OpenRouter |
| Default text answer model | `z-ai/glm-5.3-flash` on Wafer US; Gemini is an explicit selectable profile. One bounded Gemini fallback is used after a GLM timeout on the mixed document/web answer path. |
| Speech | Deepgram Nova-3 ASR and Aura-2 `aura-2-thalia-en` TTS |
| Web research | Tavily search, with source text, quote and date verification in Swift |
| Local retrieval | SQLite FTS5 plus FastEmbed BGE-small on ONNX Runtime; selective Tesseract OCR |
| Local wake and voice activity | Sherpa-ONNX keyword spotting, Silero VAD, Pipecat and PipeWire echo cancellation |
| GitHub | Official GitHub MCP for reads; scoped REST/data operations for writes with remote read-back verification |

Model identifiers reflect the Swift 1.3.23 release profile. Provider availability, latency and data handling depend on operator configuration. See [context engineering](docs/CONTEXT-ENGINEERING.md) and the [prompt registry](docs/PROMPT-REGISTRY.md).

For replication, check out the release tag and use the pinned Python dependencies. The release manifest records the exact code revision and both bundle checksums. [Reproduction guide](docs/REPRODUCIBILITY.md) · [Release manifest](deploy/pi/release.json)

## Hardware and platforms

- **Reference device:** Raspberry Pi 5 (4 GB+) with 64-bit Raspberry Pi OS or Debian 13 and Python 3.13. Swift 1.3.23 is installed. Release acceptance used injected transcripts and simulated speech controls. [Installed checks](docs/STATUS.md#swift-1323-installed-2026-12-05)
- **Optional hardware:** an RGB LED and a TM1637 display on ME2/ME3's pins.
- **Raspberry Pi 4 (4 GB or more):** untested; do not treat the Pi 5 results as Pi 4 support.
- **Development:** WSL2 is tested. Native Linux has a pinned x86_64 lock but no separate hardware qualification. macOS is expected for pure Python parts but untested; native Windows is not a development target.

See the full [platform matrix](docs/REPRODUCIBILITY.md#platform-status) and [Pi 4 notes](docs/SETUP.md#raspberry-pi-4).

## Quick start (Pi)

On a Raspberry Pi 5 or 4 (4 GB+, 64-bit Raspberry Pi OS or Debian 13), with a USB microphone and speaker connected, as your normal user:

First installation, once:

```bash
mkdir -p ~/ai231/me4-voice-document-agent && cd ~/ai231/me4-voice-document-agent
curl -fsSL -o swift https://raw.githubusercontent.com/ercallagon/ai231/main/me4-voice-document-agent/deploy/pi/swift.py
chmod +x swift && ./swift setup   # packages, verified release, models, audio, keys and optional Spotify / Home Assistant
swift start                       # returns when ready; prints the dashboard address
```

Updating later:

```bash
swift update      # latest published release; keeps configuration, keys, data and unchanged packages
```

| Command | What it does |
| --- | --- |
| `swift start` / `swift stop` | Start (models and connections warmed before "ready") / stop and release every process, the microphone and the speaker |
| `swift status` / `swift restart` | State, readiness and resources / stop, then start |
| `swift configure` | Change keys (hidden input), microphone, speaker, start mode, boot start (off by default) |
| `swift update` / `swift rollback` | Install the latest approved, checksum-verified release / go back to the previous one |
| `swift doctor` / `swift --version` | Read-only health check / installed version |

Nothing starts at boot unless you opt in, and setup and updates never start Swift. The dashboard at `https://<pi-name>.local:8765/` is optional. Everything Swift installs stays in `~/ai231/me4-voice-document-agent` (`var/runtime`, `var/config`); only systemd's unit files are in `~/.config/systemd/user`. `swift` is linked from `~/.local/bin` (as `swift-me4` if another program is already called `swift`). The dashboard sign-in token is printed at the end of setup; each browser remembers it for 30 days. [Full guide](docs/SETUP.md)

| Service | Required? | Used for |
| --- | --- | --- |
| OpenRouter | Yes | Routing, answers, agent, planning |
| Deepgram | For voice | Speech recognition and synthesis |
| Tavily | Optional | Web research |
| GitHub token (+ official MCP server) | Optional | Repository research, publishing, management |
| Spotify (one-time sign-in) | Optional | Music |
| Home Assistant MCP Server | Optional | Smart home |

A missing optional service never stops Swift. The System view and `swift doctor` say what is not configured.

## Try it

- "What does the travel policy say about receipts?" … "And for international trips?"
- "What is the total spend for March in the budget?"
- "Compare our onboarding guide with the official Python packaging guidance."
- "Turn on the light." "Switch the light to red."
- "Create a public repository called tide-clock with a page that shows the next tide, and publish it." … "Rename it to tide-times and publish a v1.0 release."

More, with what each shows, plus a guide for testing an unfamiliar document set: [docs/SETUP.md](docs/SETUP.md#demonstration-commands).

## Data and privacy

- **Stays on the Pi:** archives, extracted originals, OCR output and the index.
- **Sent to OpenRouter:**
  - the current question, and the previous one for routing;
  - for grounded answers, the retrieved excerpts;
  - for visual answers, only the original pixels in question, and only when enabled.
- **Sent to Deepgram:** audio, only after the local wake word or push-to-talk.
- **Sent to Tavily:** a phrase from your question.
- **Guarded:** a private-detail guard stops document text from leaving through web, GitHub or MCP-service queries the model writes.
- **Credentials:** owner-only files under `~/ai231/me4-voice-document-agent/var/config/credentials/`. They are never logged.

## Documentation map

| Document | Use it for |
| --- | --- |
| [AGENTS.md](AGENTS.md) | Entry point for coding agents: rules, commands, release workflow |
| [docs/READINESS.md](docs/READINESS.md), [docs/FINAL-ACCEPTANCE.md](docs/FINAL-ACCEPTANCE.md) | Readiness matrix and release acceptance record |
| [docs/HANDOVER.md](docs/HANDOVER.md) | The current release and the remaining acceptance gates, in order |
| [docs/HISTORY.md](docs/HISTORY.md) | ME3 to ME4: every baseline, benchmark round and decision area, with commits and results |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/ARCHITECTURE-FREEZE.md](docs/ARCHITECTURE-FREEZE.md), [docs/CAPABILITIES.md](docs/CAPABILITIES.md) | How it is built, the freeze candidate, capabilities and evidence |
| [docs/REPRODUCIBILITY.md](docs/REPRODUCIBILITY.md), [docs/WSL-DEVELOPMENT.md](docs/WSL-DEVELOPMENT.md) | Independent setup, platform support, pinned tests and release reproduction |
| [docs/DECISIONS.md](docs/DECISIONS.md), [docs/STATUS.md](docs/STATUS.md), [docs/BENCHMARK.md](docs/BENCHMARK.md) | Decisions, dated measurements and benchmark protocols |
| [docs/EVALUATION.md](docs/EVALUATION.md) | Report-ready evaluation with explicit evidence labels and the official-benchmark status |
| [docs/EXPERIMENT-ARCHIVE-2026-12-04.md](docs/EXPERIMENT-ARCHIVE-2026-12-04.md) | Detailed measurements retained from the 2026-12-04 status-log consolidation |
| [docs/SETUP.md](docs/SETUP.md), [deploy/pi/UPGRADE.md](deploy/pi/UPGRADE.md), [deploy/pi/ACCEPTANCE.md](deploy/pi/ACCEPTANCE.md) | Install, upgrade, Pi acceptance |

## Benchmark and evidence

- **Class RAG benchmark** (me4-rag-bench): the adapter and protocol are documented in [docs/BENCHMARK.md](docs/BENCHMARK.md). The official class-v1 run has not been made. See the [evaluation report](docs/EVALUATION.md) for what is measured and what remains unavailable.
- **Status:** dated results for each baseline, round and experiment in [docs/STATUS.md](docs/STATUS.md) and [docs/HISTORY.md](docs/HISTORY.md). Measurements remain tied to their recorded hardware, fixtures and revisions.
- **Curated evidence:** labelled JSON and CSV summaries (Pi, replay, live, offline) in [docs/evidence/](docs/evidence/).
- **Experiment scripts:** in [experiments/](experiments/README.md), with what each measured and in which round.

## Development and tests

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r deploy/pi/requirements-x86_64.lock
.venv/bin/python -m pip install -r requirements-test.txt
PYTHONPATH=src .venv/bin/python -m pytest -q
```

The suite uses synthetic fixtures, local sockets and doubles. Its egress guard rejects non-loopback connections. Optional local assets enable more tests. If a qualified Python 3.13 environment already exists, reuse it with `PYTHONPATH` pointed at this checkout's `src`; do not recreate it. The [WSL handoff](docs/WSL-DEVELOPMENT.md) and [reproducibility guide](docs/REPRODUCIBILITY.md) describe the existing-environment and fresh-environment paths.

## Known limitations

- **Physical voice:** 1.3.23 verified listener readiness, transcript-driven behavior and simulated interruption. Room measurements of wake accuracy, word error rate, speech latency and acoustic barge-in remain open.
- **Timer expiry:** 1.3.23 accepted and stored timer requests, but two Pi checks left the timers pending past their due times. Use other workflows in the demonstration. [Installed acceptance](docs/EVALUATION.md#swift-1323-installed-acceptance)
- **Evaluation:** Swift 1.3.21 has a scored WSL benchmark subset and a separate 50-case Pi corpus acceptance panel. The full class-v1 score and unseen generalization remain open. See [docs/EVALUATION.md](docs/EVALUATION.md).
- **Market data:** a live Nasdaq quote passed on the demonstration Pi, but external feed availability can vary. The web snapshot fallback labels its timestamp and freshness limits and does not claim a live quote when freshness is unverified.
- **Latency:** historical physical first-audio measurements missed the 2.5 s direct and 4.5 s cited targets. No new physical latency measurement was made for 1.3.23.
- **Hardware and optional services:** Raspberry Pi 4 is untested. Spotify and Home Assistant remain unqualified with live credentials. GPIO acceptance is limited to the recorded Pi action; the current-cycle LED/display visual and acoustic observations were not made.
- **Artifacts:** PDF export is limited to legible single-page tables. JSON supports structured tabular results. DOCX and PNG generation remain deferred.
- **Lifecycle:** startup remains manual and boot start stays off by owner choice.
- **Scope and licensing:** calls and SMS are declined; no project license has been granted yet. See [docs/LICENSING.md](docs/LICENSING.md).

## Repository layout

| Path | Contents |
| --- | --- |
| `src/me4_voice/` | The application (one package; `python -m me4_voice` is the document CLI) |
| `tests/` | Unit, contract and end-to-end tests with local doubles |
| `deploy/pi/` | Installer, release builder, systemd units, configuration templates, Pi acceptance plan |
| `configs/` | Local, ignored provider files for development (`*.local.env`) |
| `docs/` | Status, decisions, architecture, capabilities, setup, benchmark, licensing, curated evidence |
| `experiments/` | Reproducible measurement scripts |
