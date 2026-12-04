# Architecture

Swift ME4 runs entirely on one Raspberry Pi as two user services. A laptop or phone only opens the dashboard. Cloud providers are called from the Pi for language and vision through OpenRouter, speech through Deepgram, and public web search through Tavily. The frozen demo release is Swift 1.3.21; release-specific verification is in [STATUS.md](STATUS.md) and [EVALUATION.md](EVALUATION.md).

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
   - The **agent** route runs LangChain's `create_agent` on LangGraph over the capability-selected ME4 tools, the GitHub read tools the question selects, and the matching MCP services.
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

## Data boundaries and generated artifacts

| Data | Storage or processing | External boundary |
| --- | --- | --- |
| Uploaded originals, extracted text, OCR, embeddings and indexes | On the Pi, under the active application data directory | Not sent as a corpus. A grounded answer sends only the retrieved excerpts needed for that turn to the selected language model. |
| Images for a visual answer | Selected original page images, only when visual answers are enabled and the question selects them | Sent to the configured vision model for that request; visual captioning is separately opt-in. |
| Public research | Tavily search and fetched public pages; Swift retains verified source URLs, quotations and date provenance | Search input is a public query clause. User-document facts are checked before an outbound query and are not used as public search terms. |
| Task artifacts | Derived from the verified turn evidence, checkpointed with the task and operation plan | GitHub writes are bounded to the resolved owner/repository/ref/path. The resulting commit and artifact bytes are read back before success is reported. |
| Credentials and identity | Owner-only configuration on the Pi | Credentials are not placed in prompts, task artifacts or logs. |

The document path indexes native text first, adds selective OCR and local embeddings, then answers against retrieved original locators. Structured table operations use a validated plan and local Decimal/SQLite execution; the language model does not generate SQL. The artifact pipeline currently produces CSV, XLSX, Markdown, HTML and text-based site assets.

```mermaid
sequenceDiagram
  actor U as User
  participant J as Durable task worker
  participant W as Tavily and verified research
  participant G as GitHub MCP/REST
  U->>J: One research and publication instruction
  J->>J: Resolve exact repository, visibility, branch and artifact path
  J->>W: Search public query and verify cited pages
  W-->>J: Dated quotes and source URLs
  J->>J: Render report and bind plan to resolved destination
  J->>U: Request one scoped approval when required
  U-->>J: Approve the bound plan
  J->>G: Create or update only the approved repository/ref/path
  G-->>J: Commit and remote file metadata
  J->>G: Read back requested artifact bytes
  G-->>J: Verified remote contents
  J-->>U: Completion receipt with remote artifact links
```

The approval digest covers the workflow plan, not each individual write. Uncertain outcomes are reconciled by reading the destination and requested artifact before retrying or reporting completion. A missing or ambiguous destination does not authorize a substitute repository.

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
