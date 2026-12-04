# Swift ME4: full-duplex multimodal document agent

Swift is a full-duplex multimodal document agent designed to run on a Raspberry Pi 5. It answers questions about documents with verified citations, handles streaming speech with barge-in, performs exact spreadsheet calculations, and can research public sources, control configured devices, and run durable site and GitHub tasks. PDFs, office files, tables, text, and images share one document workflow. The Pi hosts the runtime and data; a laptop or phone can use its authenticated dashboard over the LAN. Language, speech, and public search use providers configured by the operator.

This repository continues the [`ai231`](https://github.com/ercallagon/ai231) project and preserves earlier ME submissions. Swift ME4 is the current ME4 implementation. See [capabilities and evidence](docs/CAPABILITIES.md) for the scope of prior hardware and live checks. The local architecture-freeze candidate is not yet a published Pi release.

## What it does

- **Conversation.**
  - Typed, push-to-talk, or hands-free "Hey Swift" with full-duplex barge-in on echo-cancelled audio.
  - Streaming speech recognition and synthesis through Swift's own speech MCP servers.
  - Multi-turn context.
- **Documents.**
  - Upload a ZIP of PDF, PPTX, DOCX, XLSX, CSV, Markdown, TXT or photos.
  - Indexing is progressive (native text first, then OCR and BGE embeddings), and answers cite the original file, page or row, with each quote verified.
  - Exact table calculations with no model-written SQL.
  - Optional visual answers from the original pixels.
- **Web research.** Tavily results, with quotes verified against the fetched page, publisher dates and a preference for first-party sources.
- **Everyday actions.** Time, weather, timers, alarms, reminders, the RGB LED and display, Spotify (a named song or playlist, pause, skip, volume), and any smart home exposed through MCP (Home Assistant's official MCP server).
- **Apps and GitHub.**
  - "Build and publish a page that …" generates a site, tests it in sandboxed Chromium, then publishes it to GitHub Pages and verifies it.
  - "Rename it and publish a v1.0 release" or "open a pull request and merge it" runs as one durable GitHub task. Every step is checked against your words and read back from GitHub.
  - Repository research uses the official GitHub MCP server.
- **Durable tasks.** Background work survives restarts and crashes. You can ask "how is it going?", continue, or stop.

The full ME3-to-ME4 comparison, the tool and MCP catalog, and the evidence for each row are in [docs/CAPABILITIES.md](docs/CAPABILITIES.md).

## Architecture

Two user services on the Pi:
- `me4-pi-lan` runs the HTTPS dashboard, the Pipecat voice pipeline, the router, and the LangChain agent on LangGraph.
- `me4-pi-lan-jobs` runs the LangGraph task worker over a SQLite queue.

Documents, indexes and task state stay on the Pi. SQLite FTS5 supports lexical retrieval and typed table rows; validated table plans execute through SQLite with Decimal arithmetic and source locators. The model does not write SQL. Diagram and module map: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The architecture-freeze assessment is in [docs/ARCHITECTURE-FREEZE.md](docs/ARCHITECTURE-FREEZE.md).

## Hardware and platforms

- **Reference device:** Raspberry Pi 5 (4 GB+) with 64-bit Raspberry Pi OS or Debian 13, Python 3.13, a USB microphone and a USB speaker. Prior release results are recorded per release; this local freeze candidate is not Pi-qualified.
- **Optional hardware:** an RGB LED and a TM1637 display on ME2/ME3's pins.
- **Raspberry Pi 4 (4 GB or more):** expected to work, but not tested.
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
- "Set a timer for 10 minutes." "Play Clair de Lune by Debussy." "Turn on the kitchen light."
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
| [docs/READINESS.md](docs/READINESS.md), [docs/FINAL-ACCEPTANCE.md](docs/FINAL-ACCEPTANCE.md) | **Authoritative readiness matrix:** every ME3 and ME4 requirement, its evidence label and the remaining gaps |
| [docs/HANDOVER.md](docs/HANDOVER.md) | The current release and the remaining acceptance gates, in order |
| [docs/HISTORY.md](docs/HISTORY.md) | ME3 to ME4: every baseline, benchmark round and decision area, with commits and results |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/ARCHITECTURE-FREEZE.md](docs/ARCHITECTURE-FREEZE.md), [docs/CAPABILITIES.md](docs/CAPABILITIES.md) | How it is built, the freeze candidate, capabilities and evidence |
| [docs/REPRODUCIBILITY.md](docs/REPRODUCIBILITY.md), [docs/WSL-DEVELOPMENT.md](docs/WSL-DEVELOPMENT.md) | Independent setup, platform support, pinned tests and release reproduction |
| [docs/DECISIONS.md](docs/DECISIONS.md), [docs/STATUS.md](docs/STATUS.md), [docs/BENCHMARK.md](docs/BENCHMARK.md) | Decisions, the dated measurement log, the class benchmark |
| [docs/EXPERIMENT-ARCHIVE-2026-12-04.md](docs/EXPERIMENT-ARCHIVE-2026-12-04.md) | Detailed measurements retained from the 2026-12-04 status-log consolidation |
| [docs/SETUP.md](docs/SETUP.md), [deploy/pi/UPGRADE.md](deploy/pi/UPGRADE.md), [deploy/pi/ACCEPTANCE.md](deploy/pi/ACCEPTANCE.md) | Install, upgrade, Pi acceptance |

## Benchmark and evidence

- **Class RAG benchmark** (me4-rag-bench): it runs against `bench_adapter.py`. Readiness, Rounds 1–5, costs, and the Pi commands for the official run are in [docs/BENCHMARK.md](docs/BENCHMARK.md#pi-setup-preflight-and-smoke-for-the-next-pi-session-not-run). The official run has not been made yet; it needs authorization.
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

- **Prior releases and open Pi checks.** Historical Pi qualifications are release-specific. The consolidated candidate is laptop-qualified only. Still pending on the Pi, per [READINESS.md](docs/READINESS.md):
  - the short physical voice session (audible timer cue, barge-in timing on the Pipecat host, first-audio latency);
  - a large-file-count upload after the ingest rework;
  - the official class benchmark (packs fetched; needs the judge key and budget).
- **Latency.** First audio misses the 2.5 s (direct) and 4.5 s (cited) targets on many turns. Web research is the slowest path: Tavily page-text searches take 2.6–5.6 s each. The candidate overlaps the second search of time-sensitive questions, which saves 2.2–3.6 s on those.
- **Startup is manual** (`swift start`) by owner decision; boot start is off.
- **Not verified live:** GitHub Pages publication on a newly authorized test repository, Home Assistant, Spotify, and the GPIO LED and display. Each is tested offline against doubles or the official server binary. GitHub creation, commits, issues, rename, release and deletion were verified live on a disposable repository (laptop). The historical Pages 403 does not establish its exact authorization cause; see [FINAL-ACCEPTANCE.md](docs/FINAL-ACCEPTANCE.md).
- **Calls and SMS** are declined: they were never verified in ME3.
- **Cross-document contradictions** and some chart questions can come back partial or missing (Round 5). A missed first "Hey Swift" in one room trial is still open.
- **Licence:** none is granted yet. See [docs/LICENSING.md](docs/LICENSING.md) for the dependency and model review; PyMuPDF is AGPL.

## Repository layout

| Path | Contents |
| --- | --- |
| `src/me4_voice/` | The application (one package; `python -m me4_voice` is the document CLI) |
| `tests/` | Unit, contract and end-to-end tests with local doubles |
| `deploy/pi/` | Installer, release builder, systemd units, configuration templates, Pi acceptance plan |
| `configs/` | Local, ignored provider files for development (`*.local.env`) |
| `docs/` | Status, decisions, architecture, capabilities, setup, benchmark, licensing, curated evidence |
| `experiments/` | Reproducible measurement scripts |
