# Capabilities: ME3 to ME4

This page compares ME3 (`../../me3-voice-agent`, read-only) with Swift ME4 and lists its tools. Several detailed rows were last audited on earlier releases; their evidence labels and dates remain historical. Swift 1.3.21 is installed. For current release qualification, see [STATUS.md](STATUS.md) and [EVALUATION.md](EVALUATION.md); do not read a prior row as a new 1.3.21 test.

| Label | Meaning |
| --- | --- |
| **Pi** | Measured on the reference Raspberry Pi 5 (4 GB), at the release named in [STATUS.md](STATUS.md). Swift 1.3.21 is installed; its current measured scope is in [STATUS.md](STATUS.md). |
| **Pi replay** | Real recordings from the Pi's room microphone or echo canceller, replayed through the real code. |
| **Live** | Real providers (OpenRouter, Deepgram, Tavily) called from the laptop. |
| **Offline** | Automated tests with local doubles: a loopback fake GitHub API (also driven by the official GitHub MCP server binary), an MCP service double, and Spotify and Open-Meteo doubles. These prove contracts, not live behaviour. |
| **Not verified** | Implemented but never exercised against the real service or hardware. |

## Capability matrix

| Capability | ME3 | ME4 now | Change | Evidence |
| --- | --- | --- | --- | --- |
| "Hey Swift" wake word | Sherpa-ONNX KWS (GigaSpeech Zipformer) with Silero VAD | The same models and thresholds, wrapped unchanged (`wake.py`), opt-in hands-free mode. One wake opens a session; follow-ups need no wake phrase until "goodbye" or 60 s idle. | Wake-once sessions | Pi: 0 false wakes in a quiet room. Pi replay: every near-end onset detected. One missed first wake in a room trial is still open. |
| Full-duplex conversation and barge-in | Pipecat with PipeWire WebRTC echo cancellation | Pipecat 1.15 host (`voice_pipeline.py`) on ME3's PipeWire echo-cancel contract. Barge threshold 0.85. Each interruption stops output and fences stale audio. | Kept. Barge-in also works while Swift is thinking. | Pi replay: zero false interruptions at +40 dB echo margin. Pi room trial (pre-Pipecat host): six barge-ins, 0.5–0.7 s to silence. A physical trial on the Pipecat host is pending. |
| Streaming speech recognition and synthesis | Own ASR and TTS MCP servers (Deepgram Nova-3, Aura-2) | The same two local stdio speech MCP servers. Speech streams from its onset into a pre-opened stream. | Faster and more accurate transcripts | Live (13 recorded room turns): word errors 14.6% → 3.7%, endpoint to transcript p50 2.81 → 0.51 s. |
| Push-to-talk voice | Browser | Browser Start and Stop driving the Pi's USB microphone and speaker; browser microphone also works | Pi-hosted audio | Pi: full reply heard from the Pi; first reply audio 4.32 s after Stop. |
| Multi-turn context | Session memory policy | The server holds context per conversation, with expiry and barge-in rules. The router sees recent turns and tasks. | Kept | Pi: an "it" follow-up and dated web follow-ups answered. |
| Time and date | Local zone (`Asia/Manila`) | Local zone: `ME4_TIMEZONE`, else the Pi's own zone | Restored this round (it had regressed to UTC) | Offline |
| Weather | Open-Meteo, fixed location | Open-Meteo: a named place or `ME4_WEATHER_LOCATION` | Places by name | Offline |
| Timers, alarms, reminders | Fixed demo values (10 s, 30 s, 1 min) | Spoken durations and times. Durable receipts. They survive a restart, and a missed timer is reported. | More flexible and durable | Offline. There is no buzzer or spoken expiry announcement, as in ME3. |
| RGB LED and TM1637 display | gpiozero, BCM 17/27/22 and 23/24 | The same pins (`ME4_DEVICE_BACKEND=pi`). A Pi without GPIO reports unavailable, never simulated. | Kept | Offline and simulated. Physical output on the Pi is not verified. |
| Thermostat (`set_temperature`) | A demo setpoint on the display, with no real device | Not built in. A real thermostat works through Home Assistant (`HassClimateSetTemperature`). | Replaced by a real integration | Offline (MCP double) |
| Smart home | None beyond the local LED | **New:** optional MCP services from a private config file. The example is Home Assistant's official MCP Server (`/api/mcp`). | New | Offline: stdio and HTTP with a bearer token against an MCP double. Not verified against a real Home Assistant. |
| Music | Spotify Web API: play a named song, pause, skip, volume | Spotify Connect: play a named song, artist or playlist (search, then play), pause, next, previous, volume | Restored named search this round | Offline (Spotify double). Live Spotify not verified. |
| Web research with references | Tavily, grounded answer schema | Tavily, with quotes verified against the fetched page, publisher dates, first-party preference and scoped domains | Stricter grounding | Live and Pi |
| Coding and app building | Onit worker: draft files, a sibling project folder | `site_task`: generate, run behaviour checks in sandboxed headless Chromium, one repair judged by the original checks, then publish | Executed tests | Pi: live generation, worker killed and resumed with no new spend, queued edit. Live (laptop, 2026-11-29): one typed instruction created a public repository, generated and tested the page in Chromium and pushed it; a follow-up edit was committed after approval. GitHub Pages was refused with HTTP 403 because the token lacks the Pages permission, so live Pages publication is not verified. |
| GitHub research | `github_repo_read`: repository metadata | The official GitHub MCP server's read tools: 22 allowlisted, 4–10 offered per request | Code, issues, pull requests, Actions logs, releases | Pi: GitHub read questions answered (Baseline 2). Live (laptop, 2026-11-29): two unfamiliar public repositories compared from their trees and files; a private repository of the account read; no write tool offered. Offline: official binary. |
| GitHub publishing and management | `publish_github_branch`: one branch push | **New** `github_task`: one instruction plans up to 15 kinds of operation (see below). Each step is checked against the instruction and read back from GitHub. | From one push to repository management | Offline: 35 tests against the fake API, 14 of them through the official binary. Live (laptop, 2026-11-29, disposable repository): issue, rename and v1.0.0 release from one contextual instruction with no intermediate approval; deletion waited for one approval, then GitHub returned 404 for both names. |
| Durable background tasks | Onit task runtime | SQLite job queue plus LangGraph task graph: checkpoints, `interrupt()` approvals, heartbeat, retry, cancel | Mature engine | Pi: SIGKILL mid-task resumed, restart durability, rollback |
| Approval-controlled actions | Spoken confirmation | Approval in Tasks. A signed-in typed instruction authorizes its own ordinary steps; spoken requests and deletions wait for one approval. | Scoped autonomy | Pi: reject path (GET 404 afterwards). Offline: the new authorization policy. |
| General tool execution | `run_agent_task` (Onit) | LangChain `create_agent` on LangGraph over 8 core tools, plus the selected GitHub reads and optional MCP services | Framework harness | Live (frozen acceptance sets) |
| Persistent conversation and task state | Process-local, with receipts | SQLite: turns, tasks, spend, devices | Survives restart | Pi |
| Documents | None (ME3 had no document intelligence) | ZIP intake. PDF, PPTX, DOCX, XLSX, CSV, Markdown, TXT and photos. Progressive native, OCR and BGE indexing. Cited answers checked against the original. Exact table calculations. Visual answers from the original pixels. | New in ME4 | Pi and Live (Rounds 1–5, [BENCHMARK.md](BENCHMARK.md)) |
| Phone calls and SMS | Bluetooth HFP and MAP adapters, mock-tested only, never a real call | Recognised and declined: Swift says calls aren't set up and contacts no one | Not carried: never verified in ME3 | Offline |
| Automatic VPN start | Needed for the university TTS route | Not needed: speech is Deepgram over HTTPS | Removed dependency | — |
| Setup | `scripts/setup.sh` and `swift.sh` | `setup.py init`, then `install` and `rollback`, from a pushed tag. Offline wheels checked against hashes; qualification tests gate every switch. | Reproducible, reversible | Pi: install, health, rollback (Baseline 2). Sandbox: `init`. |
| Provider spend | Ledgers | Per-turn `cost_usd` and search credits on the dashboard and in the logs | Kept | Live |

## Tool and MCP catalog (counts from the code at this candidate)

Swift decides first without a model where it can. Only what remains reaches the router, and only the agent route sees tool schemas.

| Layer | What | Count |
| --- | --- | --- |
| Fast paths (no model call) | Time and date, arithmetic, explicit device commands, task status phrases, plain document and table questions | — |
| Router routes | `direct`, `documents`, `data` (tables), `web`, `combined`, `action`, `task`, `task_status`, `agent`, `clarify` | 10 |
| Agent core tools (`agent_loop.TOOLS`) | `search_documents`, `table_calculation`, `web_research`, `calculate`, `device_action`, `start_site_task`, `start_github_task`, `task_status` | 8 (3,985 schema characters) |
| Device actions (`devices.ACTIONS`) | Light on and off, colour, brightness; timer, alarm, cancel, list; reminder, list; weather; music play (named), pause, next, previous, volume. Call and message are declined. | 16 working + 2 declined |
| GitHub reads (official MCP server v2.1.0) | 22 allowlisted of the server's 77 tools (50 read-only). 4 are always offered (`get_me`, `search_repositories`, `get_file_contents`, `list_commits`); the rest by keyword groups. | 4–10 per request (4.5–15.5 k chars, against 89.8 k for all 77) |
| GitHub task operations (`github_task.OPERATIONS`) | Create, describe, rename, archive, delete, fork a repository; write files; branch; pull request and merge; issue, close, comment; release and tag; Pages; run a workflow | 15 |
| GitHub writes through the official MCP server | `create_repository`, `push_files`, `create_branch`, `create_pull_request`, `merge_pull_request`, `issue_write`, `add_issue_comment`, `fork_repository`, `actions_run_trigger` (only in the worker) | 9 |
| GitHub REST (no official MCP tool, or GitHub itself requires REST) | Pages, releases, repository update, topics, archive, delete, issue close; every readback | — |
| Site task steps (`site_task.TOOLS`) | Generate, test, create repository, push files, configure Pages, verify Pages | 6 |
| Speech MCP servers (own, local stdio) | ASR and TTS | 2 |
| Optional MCP services (`mcp_services.py`) | Any standards MCP server over streamable HTTP or stdio, allowlisted per service, offered by request words | Configured per Pi (the Home Assistant example lists 5) |

ME3 exposed 10 tools: `set_mock_light`, `read_mock_light`, `run_device_action`, `control_music` and `run_agent_task` in conversation; `write_artifact`, `create_project_directory`, `tavily_search` and `github_repo_read` in the Onit worker; and `publish_github_branch`. ME4 keeps local work deterministic (fast paths and device actions) and adds the GitHub reads, the GitHub operations and pluggable services. A turn never sees more than 8 core schemas, plus the 4–10 GitHub reads its words select, plus the services its words select.

Measured with `experiments/mcp_tool_selection.py` ([result](evidence/mcp-tool-selection.json)). The selection reduces schema size only; routing accuracy and latency under it were not re-measured live this round.

## Integrations: kept, replaced or added, and why

| Area | Decision | Reason |
| --- | --- | --- |
| GitHub | Official `github/github-mcp-server` for reads and for every write it has a tool for. REST for the rest, and for readback. | It is the maintained, first-party server, with an ARM64 build. It has no tool for Pages, releases or repository settings, and its `issue_write` update needs a GraphQL lookup, so those stay on narrow REST calls. |
| Smart home | Generic MCP client, with Home Assistant's official MCP Server as the target. No custom code per vendor. | Home Assistant ships the server (Assist API tools). Swift's config allowlists its tools. It is expected to work with a long-lived access token (OAuth is also offered); no real Home Assistant was available to test it. |
| Spotify | Kept the custom Web API client and added search-and-play | Spotify has no self-hostable official MCP server (its first-party connector is hosted for one assistant), and community servers add a Node runtime for the same four calls. |
| Web search | Kept Tavily's REST API | Tavily also publishes an MCP server, but Swift needs the raw page text to verify quotes and per-call credit accounting. An MCP hop adds no capability. |
| Browser automation | Kept sandboxed headless Chromium over DevTools, for checking generated sites only | A general browser MCP (for example Playwright MCP) would add a Node runtime and an open browsing surface that no requirement needs. |
| Files | No filesystem MCP | Documents arrive as authenticated ZIP uploads. Giving the model file-write tools adds risk without a use. |
| Time, weather, arithmetic | Local and deterministic | Faster and free; an MCP server would add a process for a one-line answer. |
| Calendar and e-mail | Not added | No account was authorized for them. A standards MCP server can be added later through `mcp-services.json`. |
| Speech | Kept ME3's own ASR and TTS MCP servers | An inherited requirement. A native Pipecat Deepgram arm was measured as a reference. |

## Composed workflows

| Workflow | How Swift does it | Evidence |
| --- | --- | --- |
| Research, analyse, report, publish | The agent gathers verified facts (web or documents), then calls `start_github_task` with a goal that carries them. The goal may contain only figures a tool returned. | Components offline and live. The chain as a whole is not run live. |
| Read unfamiliar repositories and compare them | Agent route over the selected GitHub read tools | Live (pallets/click and fastapi/typer); offline (official binary); Pi (Baseline 2 reads) |
| Generate an app, test, publish, verify | `site_task` | Live (create, generate, test, push; Pages refused by the token's permissions); Pi (generation and recovery); offline (publish through the official binary) |
| Documents, reasoning, calculation, artifact | `search_documents` and `table_calculation`, then `start_site_task` or `start_github_task` | Live (acceptance sets); offline |
| Create a repository, follow up, rename, release | `github_task` with `context_repositories` from the conversation's earlier tasks | Live ("In that repository … rename … release", then deletion with approval); offline |
| Smart home and media in context | Device actions and MCP services; context from the conversation | Offline |
| Long task, status, recovery | Jobs, task graph, `task_status` | Pi |
