# Architecture

Swift ME4 runs entirely on one Raspberry Pi as two user services. A laptop or phone only opens the dashboard. Cloud providers are called from the Pi for language (OpenRouter), speech (Deepgram) and web search (Tavily).

```mermaid
flowchart LR
  subgraph Clients
    B[Browser on laptop or phone<br>HTTPS + WebSocket, token]
  end
  subgraph Pi["Raspberry Pi 5 (4 GB)"]
    subgraph D["me4-pi-lan (dashboard, voice, agent)"]
      W[aiohttp dashboard<br>voice_server.py]
      V[Pipecat pipeline<br>voice_pipeline.py]
      K[Wake + VAD gate<br>Sherpa KWS, Silero]
      S[Speech MCP servers<br>ASR, TTS: stdio]
      R[Turn coordinator<br>fast paths, router: agent.py]
      A[LangChain create_agent<br>on LangGraph: harness.py]
      DOC[(Document index<br>SQLite FTS5 + BGE vectors)]
      DEV[Devices<br>LED, display, timers, Spotify, weather]
      GR[GitHub MCP reads<br>official server, allowlisted]
      SV[Optional MCP services<br>e.g. Home Assistant]
    end
    subgraph J["me4-pi-lan-jobs (worker)"]
      Q[(Jobs queue<br>SQLite)]
      T[LangGraph task graph<br>checkpoints, interrupt approvals]
      ST[site_task: generate, test in Chromium, publish]
      GT[github_task: plan, check, write, read back]
    end
    MIC[USB mic] --> PW[PipeWire echo cancel] --> V
    V --> SPK[USB speaker]
  end
  B <--> W
  W --> R
  V --> K --> S
  S --> R
  R --> A
  R --> DOC
  R --> DEV
  A --> DOC & DEV & GR & SV
  R -- task --> Q
  A -- task --> Q
  Q --> T --> ST & GT
  ST & GT --> GH[(GitHub)]
  GR --> GH
  R & A -.-> OR[(OpenRouter)]
  S -.-> DG[(Deepgram)]
  A -.-> TV[(Tavily)]
```

## One turn

1. **Input.**
   - Typed text arrives on `/api/turn`.
   - Speech goes through the Pipecat pipeline. The local wake and VAD gate opens a session. Audio streams from speech onset into the ASR MCP server. The final transcript becomes the turn.
2. **Fast paths, with no model call.** Time and date, arithmetic, explicit device commands, task status phrases, and plain document or table questions whose words match indexed files.
3. **Router.** One structured OpenRouter call (`agent.decision`, strict schema, minimal reasoning) picks a route. Its inputs:
   - the question and recent turns;
   - which indexed files contain the user's words;
   - the indexed tables;
   - recent tasks;
   - the connected GitHub reads and MCP services.
4. **Single routes** answer directly: a cited document answer, an exact table calculation, verified web quotes, or one device action.
   - The **agent** route runs LangChain's `create_agent` on LangGraph over the 8 core tools, the GitHub read tools the question's words select, and the matching MCP services.
   - Middleware enforces the safeguards in every case: the private-detail leak guard on outbound queries, figures that must come from tools, action receipts instead of model claims, wall-clock and token limits, and a cancel check before each side effect.
5. **Output.** Cited and agent answers are verified first, then spoken as one unit. Direct, tool-free answers stream sentence by sentence. A barge-in stops the output and fences stale audio.

## Background work

- Anything that writes outside the Pi is a durable job: building and publishing a site, or managing GitHub.
- The worker claims jobs from SQLite and runs each one as a LangGraph entrypoint with synchronous checkpoints.
- Approvals are `interrupt()`s bound to a plan digest.
- An external write records an in-flight marker first. After a crash its outcome is "unknown", and a retry reads GitHub before writing again.
- `github_task` makes one structured planning call. Deterministic rules then check every planned step against the user's own words:
  - Scope: the repositories named, created or used earlier in the conversation.
  - Verbs: merge, archive, rename, close, delete and run must appear in the instruction.
  - Ownership: writes go only to the user's own repositories, except issues, comments, forks and pull requests on a named repository.
  - Never allowed: force-pushes, visibility changes, security settings, or credentials in file content.

An optional owner profile (`profile.py`, a private local file) answers identity questions on the Pi and supplies facts to personal-website builds. See [CONTEXT-ENGINEERING.md](CONTEXT-ENGINEERING.md#12-owner-profile-personalization).

## Where things live

| Concern | Module |
| --- | --- |
| HTTP, WebSocket, auth, uploads | `voice_server.py`, `zip_intake.py` |
| Voice runtime | `voice_pipeline.py`, `wake.py`, `speech.py`, `speech_service.py`, `deepgram.py`, `pi_ptt.py` |
| Turn routing and answers | `agent.py`, `conversation.py`, `grounded.py`, `research.py`, `tables.py` |
| Agent harness | `harness.py`, `agent_loop.py` (tools and guards), `llm.py`, `openrouter.py` |
| Documents | `index.py`, `progressive.py`, `ooxml.py`, `visual.py`, `visual_captions.py`, `corpus_upload.py`, `__main__.py` (CLI) |
| Devices and media | `devices.py` |
| MCP clients | `mcp_reads.py` (GitHub reads), `mcp_services.py` (optional services), `github.py` (writes) |
| Durable tasks | `jobs.py`, `task_graph.py`, `site_task.py`, `github_task.py`, `task_status.py` |
| Deployment | `preflight.py`, `deploy/pi/setup.py`, `deploy/pi/build_release.py`, the systemd units |
| Benchmark | `bench_adapter.py` (class RAG adapter), `acceptance.py` (frozen live sets) |

Model routes, prompts, context limits, observed token use and latency, and known gaps are in [CONTEXT-ENGINEERING.md](CONTEXT-ENGINEERING.md).

Design decisions and the evidence for each are in [DECISIONS.md](DECISIONS.md).
