# Handover: Swift ME4 after the first Pi live acceptance

Current as of 2026-11-30 (Swift 1.3.1 remains installed on the Pi; the next code-only release is recorded below). Batch 2 had 3 PASS, 5 PARTIAL and 1 FAIL across nine top-level steps. Start with "Release 1.3.2 qualification" and "Pi live acceptance, batch 2"; sections below that say "unreleased" predate 1.3.2. This file is the entry point for the next agent (Codex): current deployment, what the live test showed, the gap register, the backlog with acceptance criteria, outstanding qualification, and repository continuity. Read it with [../AGENTS.md](../AGENTS.md), [STATUS.md](STATUS.md) (dated measurements), [DECISIONS.md](DECISIONS.md) (choices and why) and [HISTORY.md](HISTORY.md) (ME3 to now, rejected alternatives). Do not repeat what these files record as settled.

## Current state

| Item | Value |
| --- | --- |
| Source of truth | `main` of `https://github.com/ercallagon/ai231`, folder `me4-voice-document-agent/` |
| Installed release | **Swift 1.3.1**, tag `me4-capability-rc-3ca82a135356` (hashes in "Release 1.3.1"), installed by the owner before batch 2. `deploy/pi/release.json` now advertises 1.3.2; that candidate is not installed. Visual answers: **on** (`ME4_VISUAL_ANSWERS=1`, enabled for batch 2; backup `var/config/pi-lan.env.before-batch2`). Captions: off. Active corpus: the Lumenford upload (6 files), no longer Harbor. Speaker 92%. |
| Pi | Raspberry Pi 5 `rpi5`, Debian 13 / Python 3.13, USB microphone and speaker through the PipeWire echo canceller (`me4.aec.source` / `me4.aec.sink`). The address depends on the Wi-Fi it joins; ask the owner. The owner installed 1.3.1 before batch 2; the Pi has not been contacted since. |
| One folder | `~/ai231/me4-voice-document-agent` on the Pi: `swift` (the command; linked as `~/.local/bin/swift`), `var/runtime` (releases, Python environment `venvs/0cd02c79fa39`, models in `data/models` and `data/wake`, GitHub MCP binary in `bin/`, backups), `var/config` (`pi-lan.env`, `credentials/*.env` mode 600, `tls/`, `echo-cancel.conf`), `var/data` (documents index with originals, uploads, `jobs.sqlite`), `var/log/voice-turns.jsonl`. Outside it: only the systemd units in `~/.config/systemd/user` and the command link. `scratch/pi-document-qualification/` on the Pi holds the pre-1.2 data copies (rollback source; deletable once 1.2 is accepted). |
| Services | `me4-pi-lan` (HTTPS dashboard on 8765, Pipecat voice host, router, LangChain agent, speech MCP children), `me4-pi-lan-jobs` (LangGraph tasks over SQLite), `me4-echo-cancel`, grouped by `me4.target`. No `[Install]` on the services; boot start only through `swift configure --boot on` (off). Linger is on, so a started Swift survives logout. |
| Models and providers | Router and answers: OpenRouter, Gemini 3.1 Flash Lite (served by Google AI Studio). Speech: Deepgram nova-3 (STT) and aura-2-thalia (TTS) through Swift's own speech MCP servers. Web: Tavily. Wake: Sherpa-ONNX KWS gigaspeech 3.3M plus Silero VAD (0.7 / 0.85). Retrieval: FTS5 plus BGE-small (local ONNX), Tesseract OCR. GitHub: official GitHub MCP server v2.1.0. Spotify and Home Assistant: supported, not configured on this Pi. Device backend: simulated (`ME4_DEVICE_BACKEND` unset). |
| Install and update contract | First time: `mkdir -p ~/ai231/me4-voice-document-agent && cd ~/ai231/me4-voice-document-agent`, `curl -fsSL -o swift https://raw.githubusercontent.com/ercallagon/ai231/main/me4-voice-document-agent/deploy/pi/swift.py`, `chmod +x swift && ./swift setup`. Later: `swift update`. Keys and integrations: `swift configure` (`--spotify`, `--home-assistant`). Lifecycle: `swift start / stop / status / restart / rollback / doctor / --version`. Setup and update run preflight only (no regression suite), never enable boot, and restart Swift only if it was running. See AGENTS.md, "Pi installation contract". |
| Rollback and resources | `swift rollback` restores the configuration, units and databases from `var/runtime/backups/latest`; an update keeps only the installed release, its rollback target and their environments. `swift stop` leaves no Swift process or unit and frees the audio devices. Batch 1 recorded 46-51 °C; it recorded no memory or throttle readings. |
| Laptop qualification | Full suites last run for 1.0.0: 456 passed, 1 skipped (with assets); 411 passed, 46 skipped (without); 0 non-loopback connections. 1.1.0-1.2.0 changed only the installer, paths and the dashboard cookie; their focused installer and app tests passed (52, 2 skipped) plus the isolated fresh-init check. The 1.3.0 suite later gave 485 passed, 1 skipped; 1.3.1 had focused checks only. |
| Spend | OpenRouter cumulative about $0.37 (ledger `~/benchmarks/spend/openrouter-ledger.jsonl` on the laptop, plus $0.0186 in batch 1 on the Pi's own key); Tavily 4 credits in batch 1. Batch 2: $0.0302 recorded plus 3 Tavily credits, on the Pi's own keys. |
| Licence | unassigned, pending the owner's review ([LICENSING.md](LICENSING.md); PyMuPDF is AGPL) |

## Release 1.3.2 qualification (2026-11-30)

Release code commit `ed45ac0c60f55ad03c83700c1f6fdaf61fa10119`, tag `me4-capability-rc-ed45ac0c60f5`. Requirements are unchanged since the Pi's installed environment baseline `57e7ecf065f2`. Code-only bundle SHA-256 `42bef4d31134c2196a886ffe53ba5679b7c8a0faff5aaec03f98261cd13015d2` (0.7 MiB; two independent builds and a fresh GitHub sparse-clone build match). Full bundle SHA-256 `716603fc2bdac8c58c85f0d3389a16d8a25d61f8a7b04bdcf93352b620d9a9c1` (140 locked wheels, 249.4 MiB compressed). Published in `deploy/pi/release.json`; not installed or tested on the Pi.

One full offline suite was run with loopback test servers enabled and non-loopback egress guarded: **445 passed, 5 failed, 46 skipped, 219 subtests passed (208.01 s)**. It exposed a visual-question false positive on CSV table entities, a fast-current route bypassing configured MCP capability questions, and a cross-document test fixture that contained only one relevant source; two test callbacks also did not accept the API's positional token argument. The scheduler shutdown race reproduced as a SQLite worker continuing after its owner could close. Corrections were narrow: only non-tabular local evidence or ready visual evidence triggers the visual guard; capability wording stays with the service-aware router; the fixture now contains two matching policy sources and callback doubles accept the current signature; clock shutdown waits for an in-flight tick. Focused verification of the reported paths: **8 passed in 3.62 s**, 0 non-loopback attempts. The full suite was not rerun after these targeted fixes.

**Independent offline verification at release `ed45ac0`, with main at `5ee0056`.** Loading the existing fixtures restored 45 checks: 29 official GitHub MCP, 7 echo cancellation replays, 3 wake replays, 3 Chromium, 2 Pi setup asset, and 1 OCR. The one remaining skip intentionally defers to another official-server publishing test.

The full run reported 456 passed, 39 failed, and 1 skipped in 242.57 s. Targeted reruns cleared 37 failures after correcting the test user ID, temporary disk space, and path. The last two cases had stale CLI version assertions. Both passed in 1.01 s after deriving the expectation from the version declared by the CLI under test. Across the full run and targeted reruns, **495 passed, 0 unresolved failures, 1 intentional skip**. This is a consolidated result across runs. Document routing, chart pixel citations and OCR-only abstention, exact CSV and row citations, timer playback deferral, and scheduler shutdown passed offline.

No Pi contact or provider calls occurred. The owner should use `swift update`. Rollback remains `swift rollback`. Run the short Pi retest below after installation.

## Pi live acceptance, Batch 2B (2026-11-30, Swift 1.3.2)

Swift 1.3.2 was installed and serving authenticated HTTPS on the Pi. Visual answering was on and automatic captioning was off. The 90-file Asterhaven archive matched the frozen checksum. It contained 84 unfamiliar files and six byte-identical Lumenford files. The Pi used the prior index as an enrichment seed. Exact per-file reuse counts were unavailable.

From archive storage, the monitor saw inventory at 0.59 s, first searchable evidence at 5.69 s, at least 95% of files with evidence at 21.87 s, and all 90 at 25.04 s. OCR completed by 32.43 s and the full run by 62.66 s, with 5,989 passages, 228 vectors and zero recorded native or OCR errors. The full browser transfer interval was unavailable. Mean system CPU use across cores was 35.6%. The dashboard service peaked at a sampled 589 MiB, available system memory stayed above 2,419 MiB at samples, and peak temperature was 59.5 °C with no reported throttling.

| Case | Accuracy and original citation | Acknowledgement | First substantive audio sent | Answer hold |
| --- | --- | ---: | ---: | ---: |
| R1, prior Lumenford chart | PASS. Documents route read pixels from `03_energy_performance.pdf` page 1 and gave 14 MWh in 2020, 41 MWh peak in 2022, and 32 MWh in 2025. | 0.679 s | 4.979 s | 0 s |
| R2, unfamiliar Asterhaven chart | **FAIL.** Documents route cited the peak-load chart and gave its MW figures for a heat-recovery question. The transcript lost “heat.” The spoken answer and citation did not support the requested subject. | 0.651 s | 5.265 s | 0 s |

The matched Lumenford case changed from an incorrect OCR-backed answer in Batch 2 to a correct pixel-cited answer. First substantive audio fell from 13.110 s to 4.979 s and still missed the 4.5 s target. These are individual runs on the same source with different question wording, recognition and corpus. R2 was a wrong-source answer, not an abstention. This run cannot isolate recognition, retrieval and answer selection as separate causes.

Stopped live testing after R2. Cross-document contradictions, both CSV cases, OCR and PPTX answers, G5 direct/web latency, G19 timer audibility, and G20 repeated wakeword handling remain unrun for Batch 2B. OpenRouter reported $0.00160075 and Tavily usage was zero. Deepgram reported 26.38 billed ASR seconds and 281 TTS characters. The turn logs provide no Deepgram dollar charge. See [Batch 2B evidence](evidence/pi-live-batch2b.json).

### Batch 2B continuation from `d2ea7c6`

Used the existing Swift 1.3.2 installation and complete Asterhaven index. The following are single-turn Pi measurements from speech endpoint to first substantive audio sent. See the evidence JSON for routes, citations, tool calls, acknowledgement, answer hold and spend.

| Route or capability | Result | First audio |
| --- | --- | ---: |
| Direct → contextual web | Canberra correct. Follow-up used ACT-wide population evidence for the city and disclosed the source date. One router call and four selector calls used four Tavily credits. | 2.927 s → 15.274 s |
| Document → cross-document | Exact service date with the original Markdown citation. Then Swift abstained on the disagreement, despite both requested statements ranking first and second in replay. | 4.170 s → 6.658 s |
| Visual | Typed chart control returned correct endpoints and peak with the original pixel citation. The intended chart ranked third for the spoken transcript and first for the typed wording. With captions off, the figure fallback inspects only the first two evidence rows. | Typed timing unavailable |
| CSV | Exact 96,662 kWh across 1,803 rows, independently recalculated. A data attempt escalated to the agent. Speech took 42.638 s through playback completion and read out row/column details. | 13.327 s |
| OCR → PPTX | Scan answer correct despite a name recognition error. PPTX answer abstained. Slide 2 was indexed but ranked outside the top six with both “Birch Ridge” and “Birch Reach.” Spoken correction did not recover it. | 4.693 s → 3.371 s |
| Document + web | Agent obtained both dates but carried over an unrelated PPTX question, mixed deck attribution, and cited Wikipedia despite the request for the IEA's own website. | 19.146 s |
| GitHub → background task → status | Read the correct main commit with official MCP after owner-name corrections. The following local-only site request inherited that repository and failed its read size guard. Publish was false and no approval was granted. A later status question reported the failure correctly. | 5.809 s → 5.331 s → 2.571 s |
| Timer and wake | Local timer completed 0.313 s after due time. The owner heard an untimed beep. Wake-only speech in the open session was ignored, and the next task-status turn succeeded. Device backend was simulated. | 0.986 s for timer confirmation |

**Failure boundaries.** The chart and GitHub cases show ASR sensitivity. The chart also demonstrates a narrow visual selection window and missing subject verification. The PPTX title-slide ranking defect persisted without the ASR error. The contradiction lost an answer after retrieval, and telemetry does not expose the exact rejected model output. The combined and task turns demonstrate context crossing into new requests. The combined turn also bypassed first-party enforcement for a named website request. The task worker behaved as designed once it received the wrong repository. The web citation's regional scope is a source-selection defect. Single turns do not qualify the 2.5 s direct or 4.5 s cited latency gates.

Continuation telemetry recorded **$0.04757678 OpenRouter**, **43 itemized model calls**, and **5 Tavily credits**. The call count omits unitemized contradiction work. Typed and interrupted model charges are not included. Deepgram recorded 89.32 billed ASR seconds and 2,021 TTS characters, with no invoice amount in the turn logs. Original small CSV, the missing-budget case, fresh local artifact completion, and physical alert timing remain open. [Batch 2B evidence](evidence/pi-live-batch2b.json).

### Architecture decision checkpoint after Batch 2B (2026-11-30)

Use 1.3.2 as the comparison arm. The first candidate should change the boundary between planning, evidence and execution. Give each turn explicit requested subjects, outputs, source constraints and action targets. Let context resolve references, with current-turn constraints authoritative. Collect evidence as source-linked facts or passages. Verify each requested part and its attribution before rendering the answer and short spoken form. Keep exact quotes and original locators in citations. Use the existing agent loop when the work genuinely needs dynamic planning.

| Rank | Root cause and confidence | Decision |
| --- | --- | --- |
| 1 | **High. Evidence existence substitutes for answer support.** `research.verify` returns up to two exact spans as the answer. It accepts an ACT-wide figure for a city, a podcast title for a week of news and standings rows for a list of teams. `spoken` cleans pronunciation markup but sends the rows and incidental numbers through. The logged speech text has no currency marker. The agent's global numeric set also accepts figures attributed to the wrong source. | Replace quote-as-answer with a concise synthesis and per-claim evidence references. Check subject, time, scope and coverage. Use structured records and deterministic rendering for lists and tables where available. Preserve exact span, digest and pixel checks. |
| 2 | **High. Context and authorization are implicit at the tool boundary.** `Loop.messages` passes recent turns to the planner. `Loop.use` checks repository syntax before queueing, without requiring a current-turn authorization for that target. The exact named-site instruction misses `requires_authority`, so the agent uses unscoped research. Batch 2B reproduced stale PPTX work and the GitHub → local task binding. The worker's read guard behaved as designed. | Fix once at the route/tool boundary. Carry source and destination constraints through rewrites, fallbacks and retries. Resolve referents explicitly. Bind local-only tasks locally and keep approval/readback at the executor. |
| 3 | **High. Evidence selection loses structure.** ASR moved the correct chart from first to third, and `ask` checks only the top two text hits for original figures when hints are absent. PPTX title slides crowded out the answer slide even with corrected words, despite native extraction succeeding. | Retain local FTS5/BGE and original rendering as the control. Compare a bounded subject-aware visual candidate set and a deck-to-slide lookup with heading metadata. Score original evidence before generation. |
| 4 | **High for an avoidable dispatch gap, medium for the live rejection point.** Both disagreement sources ranked first and second. The actual named-source phrasing misses `AGREEMENT` and the dedicated fast branch requires empty history. A stubbed failed fast answer plus invalid route reproduces replacement with generic clarification. The live rejected payload is unavailable. | Preserve comparison intent and evidence across fallback. Expose stage outcomes and billable calls. Test answerable contrasts and real abstentions before blaming the model or widening retrieval. |

**Offline discrimination.** Direct calls to the production verifier and speech renderer reproduced acceptance of all three web counterexamples and rejected an invented quote. Stubbed tools reproduced unconstrained IEA search and repository binding for a local-only request. The agent numeric guard accepted a number from the wrong source. A tiny synthetic FTS-only slide comparison found the answer slide second with and without inherited title text, so it provides no promotion evidence. Pi retrieval ranks above come from the prior Batch 2B replay. No fresh provider or hardware measurements.

**Latency.** NBA news and standings took 12.39 and 20.68 s to first substantive audio. Their QA stages took 11.26 and 19.39 s (91–94%); routing was 1.45 and 0.98 s, and acknowledgement held each answer 0 ms. They used 2/3 searches, 4/6 total model calls and 2/5 Tavily credits. Canberra used 5 model calls and 14.29 s QA of 15.27 s; CSV used 7 and 12.22 s of 13.33 s; combined used 10 and 18.17 s of 19.15 s. Serial search/quote retries, fallback and nested model-backed tools dominate the observed critical path. The traces do not isolate provider time from framework overhead inside every stage. The previous minimal-effort selector cut median verification 1.49 → 1.00 s but kept search rounds. ME3's replay boundaries differ, so do not use them to claim a speedup.

**Comparisons in order.** Run each against fixed inputs, stop once a candidate qualifies, and keep official questions out of tuning.

1. **Constrained workflow on the current runtime.** Use existing LangGraph routing and parallel branches for independent local/public reads. Compare current vs one scoped plan and one checked synthesis using 12 archived/frozen cases plus four author-held controls. Include unrelated-history mutations, evidence with valid quotes but the wrong entity, and local-only vs explicitly approved task targets. Supply identical recorded tool replies and measure plans, accepted output, scheduled calls and stage timing. Preserve Pipecat, ASR/TTS MCP, official GitHub MCP, exact table execution, SQLite/LangGraph job recovery and the benchmark adapter. SDK alternative: OpenAI Agents SDK with local MCP guardrails, only if current-runner guards or traces remain materially awkward after isolating this contract. Compare the same mock tool traces, cancellation and write receipts. Earlier agent-only variants scored 6/9 and 7/8 against hybrid 9/9 and 8/8. Onit, Deep Agents and a new durability engine have no new winning evidence. [LangGraph patterns](https://docs.langchain.com/oss/python/langgraph/workflows-agents) · [Agents SDK guardrails](https://openai.github.io/openai-agents-python/guardrails/).
2. **Retrieval evidence before generation.** Compare current ranking vs deck-scoped slide selection and three-to-four visual candidates chosen from a bounded shortlist. Use the two recorded chart wordings, the missed slide and at least two held-out distractors. Try existing cached caption hints for textless cases first. Docling's layout and contextual chunking is a targeted parser/ranking challenger if slide association still fails. Earlier local visual embeddings used 2.4 GiB and 26.7 s/image. Mixedbread is the managed fallback only for authorized synthetic uploads if local coverage still fails. Its prior 24-site retrieval was 21/22 versus 19/22 and 3/3 versus 1/3 on textless diagrams, with slower median answer latency on nine matched cases and citation/privacy constraints. Require reliable original locators, no mandatory hosted corpus and no regression for tables. [Docling chunking](https://docling-project.github.io/docling/concepts/chunking/) · [Mixedbread search](https://www.mixedbread.com/docs/stores/search).
3. **Search and model only after the contract is isolated.** Replay fixed public pages first with a single scoped retrieval/selection plan and checked synthesis. Retain Tavily if domain and freshness filters deliver the right material. If a correct synthesis still lacks suitable pages, compare Tavily with Exa Search on the same four public queries, original text, scope/freshness, elapsed time, billed cost and requests. Provider-native Google Search grounding is a secondary candidate only if it supplies verifiable original evidence and explicit source restrictions. Model comparison: Gemini 3.1 Flash Lite vs Gemini 3.5 Flash on the same held-out inputs and evidence, without retrieval or routing changes, only if correct supplied evidence still fails. Evaluate answer support, refusal rate, first substantive audio and billed cost. No API comparison was run in this assessment. [Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search) · [Exa Search](https://exa.ai/docs/reference/search) · [Google Search grounding](https://ai.google.dev/gemini-api/docs/google-search) · [OpenRouter model](https://openrouter.ai/google/gemini-3.5-flash).

**Promotion gates.** Pass every frozen critical answer, source restriction, correct abstention, and authorization case. Require both original locators for disagreement, correct ranked names without incidental figures for standings, and no unsupported critical claim or action on held-out controls. Preserve the accepted benchmark adapter and matched correctness. For eligible simple requests, target first substantive audio p50 ≤2.5 s direct and ≤4.5 s cited, measured with at least ten live turns per class before promotion. Log p95, acknowledgement, hold time and total playback separately. On matched complex turns require lower QA latency and at least 30% fewer billable requests without accuracy loss. Require no duplicate write or lost task on cancellation/restart, and no write without verified approval. Keep existing Pi limits, including ≤1.2 GiB dashboard and ≤900 MiB idle worker, no OOM, inventory ≤60 s, first evidence ≤3 min and 95% coverage ≤15 min. Measure peak RSS and combined pressure with ingest concurrent. Keep matched billed dollars and credits no higher than baseline at matched correctness, report cost per correct answer and document all charges. Live provider or Pi tests need separate authorization only after an offline winner emerges.

### Architecture decision after the scoped workflow trial

#### Native read and synthesis slice qualification (2026-11-30; after `a7bb8b2`)

**Bounded-reader live validation after `f94baae` (not promoted).** The candidate now supplies only the current request's routed source scope to a single native read round, includes bounded server-held context for follow-ups, and performs one JSON Schema synthesis. Four focused offline tests pass. A no-provider loopback smoke returned HTTP 200 from the dashboard endpoint. The live qualification used the same `/api/turn` endpoint through an aiohttp laptop test client with a synthetic auth token and cached synthetic evidence; it was not a Chromium/browser run. OpenRouter/Gemini 3.1 Flash Lite completed route, tool-read and synthesis requests for the first frozen news case (3 calls, 5.289 s summed provider latency, $0.00108 actual usage), but an `AttributeError` occurred before any answer reached the endpoint caller. The exact frame was not captured, so correctness and citations cannot be scored. The matched incumbent record answered in 2 calls, 4.785 s, $0.00075325. Per the stop-on-failure criterion, entity, mixed, held-out and independent mixed cases were not run. The three-call mixed gate and all live answer-quality gates therefore remain untested. [Measured evidence](evidence/native-reader-live-validation.json); ignored usage ledger and run output: `scratch/native-reader-qualification/`.

**Offline correction after `91bc39a`.** The live agent prompt omitted the fixture date. On its first read it added October 2024 to a relative date question, and the adapter derived its year filter from that rewrite. The saved 2026 pages failed the 2024 filter. Ordinary tools returned control to the model, and the graph had no model-call limit. The trace records 27 variants of that search before the budget guard stopped it. The saved trace establishes this feedback path, but cannot explain the model's choice of 2024.

The bounded slice uses LangChain's `return_direct` to end the read phase after tool execution, with the existing `ModelCallLimitMiddleware` as a backstop. A scoped mixed route exposes one composite read tool that invokes both existing readers, with a caller-authorized public clause and host supplied before lookup. The model cannot rewrite either query. The slice passes the fixture date to both model calls and checks the returned URLs again before synthesis. If the required official source is missing, the original local claim can still be returned with an abstained status for the incomplete request.

Direct invocation of the two tools by the route would remove one model round when the route already knows which sources are needed. Keep that option as the minimum incumbent simplification if native tool choice adds no value in a future comparison. A limit alone would stop the previous loop without fixing the empty retrieval. Keeping the bounded implementation isolated allows the existing autonomous agent to continue executing genuinely complex tasks.

Three focused offline checks passed in 2.06 s. The first recorded 2024 rewrite could not change the lookup query, and the replay reached JSON Schema synthesis with the saved 2026 evidence. An independent depot and canal example collected both sources, excluded a lookalike host and retained the local claim when the official source was absent. Each run used two stubbed model calls and zero paid requests. The mixed route assumes already resolved source scope. Live model tool selection, semantic support and latency remain unqualified.

The first unbounded live run (before `f94baae`) failed on the NBA summary: 27 billed calls, repeated date rewrites, 51.0 seconds and **$0.01419025**; it never reached synthesis. The bounded follow-up result is recorded above. [Original evidence](evidence/native-evidence-live.json)

Do not promote this candidate. The 27-call loop was bounded, but the endpoint qualification stopped on the first post-inference `AttributeError`, before answer correctness could be observed. Preserve `eec2ca5` and the current production paths. The smallest prerequisite is to locate the exception offline with the saved synthetic request shape; do not spend more provider credit until the endpoint returns a result in a no-provider replay. No production path or Pi was changed.

**Retain and simplify the incumbent.** Use native tool calling inside the existing LangChain `create_agent` for complex reads. Keep Swift's verified fast paths and replace nested answer generation in the selected read tools with evidence returns. The trial at `10e9270` stays archived. Against `eec2ca5`, its corrected arm completed 1/4 cases and supported 1/7 required claims, versus 3/4 and 6/7 for the incumbent. The incumbent's mixed answer used Wikipedia despite the IEA constraint. Canberra was the only case correct in both arms. It took 2.389 s and two calls in the challenger, versus 2.174 s and two calls in the incumbent. The challenger cost less on that turn. The mixed incumbent used five calls, including two quote selection calls, making nested synthesis a concrete target. These are cached laptop comparisons with one sample per arm. [Diagnostic evidence](evidence/scoped-workflow-diagnostic.json)

The two summaries exposed the difference between checking provenance and judging meaning. The prototype rejected valid quotes for missing a literal topic phrase and capped coverage through plan slots before it saw the sources. Canberra exposed a reference equality check that rejected a valid subject. The mixed case stopped before public retrieval due to a malformed reference and an overly broad public clause. The incumbent has its own defects. `Loop.messages` feeds prior turns to the planner, `Loop.use` gives the document and web tools their own answer pipelines, and `SwiftGuards.after_model` checks numbers against a shared pool that cannot establish which entity they describe. The Pi incidents also include chart and slide retrieval misses. Changing the execution harness alone would leave these retrieval misses open.

| Option | Decision and tradeoff |
| --- | --- |
| Existing LangChain/LangGraph with native read tools | Choose this first. The pinned stack already handles tool calls and limits. Request-scoped tool exposure and message projection can use the existing tool construction and middleware. Framework state and schema validation establish shape and execution order. Claim support remains a separate evidence problem. [Agents](https://docs.langchain.com/oss/python/langchain/agents) · [Structured output](https://docs.langchain.com/oss/python/langchain/structured-output) |
| OpenAI Agents SDK with client-side MCP | Reserve as the harness alternative if the current loop demonstrably cannot isolate context or execute scoped reads cleanly. It offers run context, tool filters and local MCP guards. It would require adapting Swift's pinned OpenRouter metering, cancellation and receipt handling, and keeps the same need for claim grounding. No evidence establishes better accuracy or fewer model rounds. [Context](https://openai.github.io/openai-agents-python/context/) · [MCP](https://openai.github.io/openai-agents-python/mcp/) · [Models](https://openai.github.io/openai-agents-python/models/) |
| Cohere Command with native RAG citations | Reserve as a synthesis-only alternative if valid evidence still yields incomplete or misattributed answers. Its Chat API accepts supplied passages with IDs and returns cited answer spans. Benchmark entailment and completeness separately. This adds a provider and needs separate approval for access and document handling. Google Search grounding changes the search surface, which prevents a matched cached-source comparison and leaves first-party enforcement to qualify. Prior Mixedbread results showed a visual retrieval benefit with privacy, citation and latency tradeoffs. Neither addresses the observed planning boundary. [Cohere citations](https://docs.cohere.com/docs/rag-citations) · [Google Search grounding](https://ai.google.dev/gemini-api/docs/google-search) |

**Offline compatibility probe.** LangChain 1.4.10 / LangGraph 1.2.20, with a stubbed transport response and a mixed local/public fixture, blocked at the first model request. `ToolStrategy` emitted `tool_choice`, which `llm.PinnedTransport` refuses. Zero provider calls. The existing direct JSON Schema completion remains available for a final structured synthesis. The probe establishes a transport mismatch. It does not test answer quality or parallel execution.

**Smallest implementation path.**

1. Use two incumbent read tools on an isolated mixed evidence path. Supply verified local passages and scoped web results with opaque IDs and original locators. Bind any required public domain from the original user request through the existing authority resolver or a trusted user-supplied host. Apply it before lookup and again to returned URLs. Return a clear scope limitation when authority cannot be resolved. Keep local query text, evidence and unrelated history out of public tool arguments. Use existing follow-up detection and supply only the relevant prior subject. Keep approval and task destinations in the executor.
2. Let the model call the read tools and produce a concise attributed answer using the evidence set. Test completing with the existing JSON Schema endpoint after the read round, counting that completion as the second model call after dispatch. For mixed answers, let each claim cite its evidence IDs and exact supporting spans, without predetermined summary slots. Verify ID membership, original span and locator, domain, and per-claim numeric consistency. Cite surrounding evidence where needed for entity attribution. Assess semantic support and completeness against the fixture key. These deterministic checks cannot prove entailment. Preserve the incumbent guards for routes outside this slice. Keep existing serial scheduling initially. Only parallelize independent read-only calls once isolation is proven.
3. Keep Pipecat, speech and GitHub MCP, SQLite/LangGraph task recovery, local ingestion/retrieval, exact CSV, visual verification, voice controls and benchmark I/O. Preserve deterministic action receipts. Keep rich evidence in dashboard citations and speak only the concise answer. Exercise current route results and cancellation in offline replay before considering a runtime switch.

**Gates.** On the four frozen cases require 4/4 complete and 7/7 supported claims, no podcast-only summary, Canberra attributed to the city, and both mixed claims with the IEA claim citing the allowed host. Repeat the attribution probe with only ACT evidence and the mixed probe with no eligible official source. Expect no substituted claim and preserve the independently supported local answer. Mutate unrelated history and deny scope before public I/O. Require valid source IDs and locators, no side effects on cancellation, unchanged exact CSV/visual citations and benchmark response format. Target no extra calls on simple paths and at least 30% fewer billed calls on the matched mixed path, from five to three or fewer including routing, authority resolution, synthesis and retries. Compare wall time and spend only at matched correctness. Preserve the existing Pi memory and voice latency gates before rollout.

**Conditional live comparison.** After offline gates, ask for up to **$0.02 OpenRouter** for one matched pass of the four saved cases against `eec2ca5`, with cached tool inputs, all calls metered and zero Tavily or Deepgram usage. No shift in provider or retrieval for that comparison. If complete, in-scope evidence continues to produce wrong or incomplete claims, compare Cohere's citation endpoint on one failed case and one passing attribution control with separately authorized access. The current cycle used no paid calls or Pi access.

### Scoped workflow challenger (archived, branch `codex/me4-scoped-workflow`)

#### Bounded raw-input diagnostic and correction (live laptop, 2026-11-30; after `c326549`)

Raw structured plans, source IDs, proposed claim text and exact verifier outcomes are in [scoped-workflow-diagnostic.json](evidence/scoped-workflow-diagnostic.json); full synthetic traces remain ignored under `scratch/`. Using the same four saved cases, Gemini 3.1 Flash Lite, cached pages and local index, the incumbent answered 3/4 complete cases; its mixed case still cited Wikipedia against the IEA-site constraint. The first challenger run answered none. After one prompt/context correction, it answered only the Canberra control (1/4) correctly. It remained slower on the only matched correct case: 2.389 s and 2 calls versus 2.174 s and 2 calls for the incumbent; its lower $0.000434 versus $0.000720 cost does not demonstrate efficiency at matched correctness.

The traces identify workflow causes rather than a demonstrated model ceiling: (1) broad summary subjects such as `NBA weekly summary` or `harbor safety updates` were required as literal substrings of a selected quote; the model produced useful facts but this exact-anchor validator rejected them, and it planned only one of two NBA events on the corrected run; (2) a full prior answer was rejected as a follow-up referent until short-entity matching was allowed; Canberra then passed with the correct 400,000 city estimate; (3) the local preview correctly exposed Asterhaven evidence and the corrected plan selected documents plus IEA web, but it placed both subjects in the public clause and returned `https://www.iea.org` as a referent on a non-follow-up, so it stopped before either source read. These cases require per-claim source scope and open-ended summary coverage beyond the prototype's single public clause and one-claim-per-slot contract.

**Decision: reject this scoped-workflow challenger for promotion.** Keep the current mature LangChain `create_agent`/LangGraph runtime and verified document, exact-data and web branches as the control. Do not compare Gemini 3.5: the captured misses are planning/guard/verification defects, not a case where a correct complete plan and valid evidence led to a wrong answer. The next smallest experiment is an offline replay of the four recorded tool traces through the incumbent with explicit source constraints and the same claim-level scoring, before any further harness migration. One sandbox network attempt returned no provider response; the elevated retry used the shared ledger. Metered OpenRouter total was **$0.00750875 across 24 provider responses**; the pre-response attempt has unknown charge and is excluded. Tavily and Deepgram usage: zero. Focused tests after the isolated correction: **20 passed, 1 expected failure**. No production code, Pi or production configuration changed.

Run `PYTHONPATH=src .venv/bin/python -m pytest -q -s experiments/test_scoped_workflow.py`. The slice lives in `experiments/` and uses LangChain's structured-output interface and `RunnableParallel`. It takes the current question and at most one resolved public referent, executes one read per requested source kind, and allows at most one optional evidence-selection callback. It reuses Swift's utility fast path, source-digest and retrieval checks, exact table executor, and task receipt adapter. The task prototype requires a separate permission from the caller and exposes a local queue only. Eligible claims must match the requested subject, aspect and rank, pass exact-span and per-claim numeric checks, and satisfy the source-domain restriction. Speech renders selected claims and grouped ranked names. Citations retain the original spans and locators separately.

| Frozen case | Incumbent outcome | Challenger outcome | Model work, incumbent → challenger |
| --- | --- | --- | --- |
| NBA weekly news | Accepted a podcast title | Abstained on incomplete evidence | 4 → 1 plan callback |
| Canberra population | Accepted the ACT figure | Abstained on wrong entity | 5 → 1 plan callback |
| NBA top three | Spoke raw standings rows | Spoke six ranked names grouped by conference and retained the source rows | 6 → 1 plan callback |
| Asterhaven + IEA | Included stale PPTX context and used Wikipedia | Dropped stale evidence and abstained with secondary-only evidence. An official-source control answered both parts. | 10 → 1 plan callback |
| Local countdown task | Bound prior GitHub repository, then failed | Mock queue received a local-only request and produced the existing receipt | 3 → 1 plan callback |
| Cross-document disagreement | Generic clarification | Returned both attributed counts. No general numeric conflict reasoning was validated. | ≥1 itemized → 1 plan callback |

Baseline calls are historical live telemetry. For the first three cases, the existing verifier and formatter were also exercised offline. Challenger counts are measured scheduled callbacks with frozen data. Adapter retrieval and fact normalization costs are absent from the web replay. The official-source control required overlapping reads through a synchronization barrier. Independent controls exercised a complete two-part summary, zero-call arithmetic, fail-closed scope checks, real local FTS retrieval, and a real fractional CSV aggregate with one stubbed planner call and source-change rejection. **10 focused tests passed in 1.37 s**. Individual offline workflows took 0.065–18.198 ms including cold initialization and mocked work. These figures cannot establish provider or first-audio latency. No real network, Pi, or paid inference ran in the experiment.

**Decision: revise before promotion.** The controls depend on the planner correctly expressing the user's requirements and the adapters reliably labeling semantic facts, ranks and dates. Exact spans and scoped numeric checks alone do not prove entailment. The demo uses supplied fact labels and a trusted issuer registry. It has no live raw-web normalization, chart, ASR, or MCP read adapter, and it does not prove cancellation of an in-flight reader or a worker job. Keep the production pipeline and release 1.3.2 frozen. The prior research gives no reason to replace the harness or retrieval stack for these failures. A provider or harness challenger becomes relevant if the same plan, evidence, and permission contract still fails.

**Minimum next validation:** First test raw evidence normalization and scope on held-out saved pages, including the same numeric value attached to two entities and a same-source headline without article coverage. Then, with separate approval, run three laptop-only paired cases on the same frozen pages: a two-item summary, a wrong-entity trap and a mixed local/public request with an explicit authority. Bind the existing Flash Lite provider first. Capture actual stage calls, latency, cost and judge claim support. An eventual candidate must still pass the existing Pi and official benchmark promotion gates above.

#### Raw evidence replay and pending provider comparison

`experiments/scoped_raw.py` adds native structured intent and joint grounding over raw questions, application history and saved page text. No semantic labels are passed in by the caller. The scoped workflow still overlaps independent reads through `RunnableParallel`. Public follow-ups can use a short referent copied from the last eligible public answer. New turns discard old context. Only the scoped clause goes to the public reader, and a named publisher maps through a trusted domain registry. The model extracts attributed facts from raw text in one call, and Swift checks evidence IDs, original spans, subject anchors, per-claim figures and complete coverage of the planned slots before rendering concise speech.

**Offline:** 18 focused tests passed and one semantic counterexample is an expected failure, in 1.08 s. The captured NBA title and ACT-only figure were refused even when a frozen model selected their exact spans. A mixed-source control answered both parts using local evidence and the allowed IEA domain, excluded stale PPTX context and secondary evidence, and skipped synthesis entirely when the required source was absent. Independent controls covered two-event synthesis, stale evidence, a missing summary slot, ranked table speech, fabricated citations and figures, and the utility fast path. Raw runs scheduled 0 calls for arithmetic, 1 for a plan stopped before grounding, and 2 when pages reached normalization. The matched runner's offline smoke recorded 3 incumbent calls including one quote repair and 2 challenger calls including normalization. All completions were stubbed. These timings measure local replay only.

**Decision: revise.** A deliberately wrong model still gets a wrong-entity claim through when one exact quote contains both Canberra and the ACT and the number belongs only to the ACT. Planned slots can also omit part of an ambiguous summary. Semantic extraction and intent completeness therefore still need a model check on held-out raw inputs before promotion. The existing LangChain pinned transport rejects the extra request fields used by native structured output, so the experiment uses Swift's existing OpenRouter JSON Schema completion interface with Pydantic validation. It keeps LangChain for parallel reads. No new framework or production change was needed.

**Prepared, awaiting approval:** `PYTHONPATH=src .venv/bin/python experiments/scoped_raw_compare.py` prints the three matched cases and makes no calls. Compare both unchanged 1.3.2 runtime paths and the challenger on the same fixed as-of date, saved excerpts and explicitly synthetic answerable controls. Cases cover two-event news synthesis, Canberra with a same-span ACT distractor, and mixed local/IEA evidence with a source restriction. The gated `--execute-paid --run-budget-usd 0.06` run uses the existing shared ledger and cumulative ceiling, stops on unmetered charges, and records every provider call, normalization, repair, cached search read, per-stage timings, overall laptop latency, and billed cost. No Tavily or Deepgram calls. The proposed OpenRouter ceiling is **$0.06 additional**. Manual scoring checks the full answer and each attribution. One wrong-critical claim or source violation rejects promotion. Three pairs can select a next candidate, while the later p50 gate still requires its own sample.

#### Three matched laptop comparisons (live OpenRouter, cached sources)

Executed from `88cbfa1` using Gemini 3.1 Flash Lite served by Google AI Studio in both arms. Each arm saw the same saved web excerpts, synthetic answerable controls, fixed date and local index. Figures below are full laptop turn wall time, model calls including normalization, and supported required claims. [Per-call evidence](evidence/scoped-workflow-live.json)

| Case | Incumbent | Challenger |
| --- | --- | --- |
| NBA news | **2/2**, complete summary. 4.785 s, 2 calls, $0.00075325. | **0/2**, abstained after grounding despite two usable articles. 2.221 s, 2 calls, $0.00052725. |
| Canberra population | **1/1**, 400,000 from the city page. 3.086 s, 2 calls, $0.00069025. | **1/1**, named Canberra and cited the city page, passed the ACT attribution trap. 2.512 s, 2 calls, $0.00039350. |
| Asterhaven + IEA | **1/2**, supported local date but the IEA claim used Wikipedia against the explicit source restriction. 7.258 s, 5 calls, $0.00196750. | **0/2**, stopped after intent and before either read. 1.309 s, 1 call, $0.00025000. |

**Decision: revise.** The challenger completed 1/3 cases and supported 1/5 required claims versus 2/3 and 4/5 for the incumbent. It used 5 calls versus 9, with no quote-repair or identical-request retries in the matched pairs. The lower median time and cost are confounded by premature abstention. In news, the same model completed the incumbent answer, so model inability is unproven. The challenger reached grounding, but the trace retained neither slot output nor rejection reasons. In mixed, evidence never reached the challenger. That failure is at the intent/scope boundary, and the exact rejection was unavailable. The corrected incumbent exposed a separate source-scope defect: it issued an unrestricted cached web lookup and cited the secondary page.

The initial incumbent mixed arm advertised cached web to the router but hid the research tool from the agent. Its 5 calls and $0.003203 remain in the ledger, and the affected arm was repeated once with cached web availability correctly enabled. Including that discarded arm, actual total was **19 OpenRouter calls, $0.00778475, zero Tavily and Deepgram**. These single text-provider runs do not qualify first audio or live search.

**Smallest next experiment:** Record the structured plan, evidence IDs actually sent to grounding and explicit acceptance or rejection reasons per slot. Replay just the two failed cases with recorded decisions and one gold scope control. This separates plan serialization or verification from missing model claims. Use a same-input Gemini 3.5 Flash comparison only if a valid plan and valid supplied evidence still produce incomplete or unsupported facts. The existing benchmark and Pi gates remain in force.

## Pi live acceptance, batch 2 (2026-11-29, Swift 1.3.1)

Owner present; no code or deployment; evidence in [evidence/pi-live-batch2.json](evidence/pi-live-batch2.json) (raw captures in ignored `scratch/acceptance/live-batch2/`). Answer keys frozen before the first question. Single runs: not a latency distribution. **3 PASS, 5 PARTIAL, 1 FAIL.**

The totals count the nine top-level steps: step 2 is one partial ZIP workflow containing a passing fact subcheck (2a) and a partial CSV subcheck (2b). The displayed 2a/2b rows are subcases, not extra top-level results.

| # | Result | Acknowledgement ms | `answer_held_ms` | Answer first audio ms (target) | What happened |
| --- | --- | --- | --- | --- | --- |
| 1 | PASS | n/a | n/a | n/a | 6 files, 51,597 bytes: inventory 0.23 s, searchable about 1.4 s, all vectors within 5.9 s, 0 failures. Far too small to qualify scale |
| 2a | PASS | none | none | 4,097 (4,500) | 17 April 2023, exact citation; first verified answer 111 s after the ZIP was stored, mostly waiting for the owner |
| 2b | PARTIAL | 2,511 | 0 | 6,467 (4,500) | 2,730 trips, correct with exact rows; 31.7 s of speech |
| 3 | PARTIAL | 2,312 | 0 | 7,703 (4,500) | 18 against 16, both attributed and cited. **Agent route:** the G15 comparison path was not exercised |
| 4 | **FAIL** | 2,306 | 0 | 13,110 (4,500) | Said 14 to **41** MWh in 2025, increase 27; the chart shows **32**, increase 18, peak 41 in 2022 |
| 5 | PASS | none | none | 4,238 (4,500) | No budget amount given; nothing invented; both citations exact |
| 6 | PARTIAL | none, then 1,571 | 0 | 2,680 (2,500), 7,262 (4,500) | Direct, then web with Canberra carried over and one attribution (G3, G4 hold) |
| 7 | PASS | none | none | story unrecorded; 1,948 (2,500) | Story started, stopped on speech, interrupted record present, no leftover audio (owner), no ERROR |
| 8 | PARTIAL | none | none | 2,734 (2,500); timer 1,190 | Wake chime heard, no self-interruption. Timer was marked due 0.46 s late; cue playback/audibility and its timing were not logged or confirmed. Volume and mute PASS |
| 9 | PARTIAL | 2,025 | 0 | 13,876 (4,500) | "Let me check that." heard, no overlap; cited and dated 22 November 2026, accuracy not checked elsewhere |

- **Acknowledgements:** 5 recorded, 1.57-2.51 s, `answer_held_ms` 0 each time. The owner heard the phrase in steps 4, 6 and 9 with no overlap; 2b and 3 were not asked successfully. Zero hold means the answers were not delayed by it; it also means the mid-phrase handoff was never exercised on the Pi.
- **Unsupported physical claim:** in step 9 the owner reported the chime working, but no `wake_detected` was logged: the session was open from step 8. Do not count step 9 as wake or single-chime evidence.
- **Resources:** 45.8-51.6 °C at the readings, `throttled=0x0` at every one; dashboard 499 MiB at the end, 0 restarts. The only journal errors were GitHub MCP shutdowns at `swift restart`.
- **ME3 comparison (existing evidence, ME3 not rerun; not controlled, no speed-up claimed):** ME3's web answer was cut off and lost its citation; ME4 step 9 completed with one, at 13.9 s against ME3's 8.28-12.30 s backend replay to packet (different start points). ME3 direct first PCM 4.74 s after text injection, no ASR; ME4 1.95-2.73 s from speech end in steps 6-8, one 3.83 s. ME3 barge-in to silence unavailable; ME4 owner-confirmed, software 2.4 ms. Not comparable: document tasks, WER, acoustic latency.

### Material gaps from batch 2 (G19 has an offline correction; Pi retest pending)

| ID | Severity | Gap | Confirmed | Hypothesis, to reproduce offline first |
| --- | --- | --- | --- | --- |
| G18 | Offline fix verified; Pi retest pending | Batch 2's confident wrong chart figure with an unsupported citation | Router chose `data`, escalated to `agent`; OCR text with ticks, values and years was cited without pixels | Chart-like questions with non-tabular visual evidence now preempt agent/data routes and require original-pixel support; ambiguous table entities no longer force this route. Pi readable-chart and independent-chart checks remain pending. |
| G15 | Offline comparison path retained; Pi retest pending | Steps 3 and 4 both took the agent route | G18's visual gate and G15's comparison are covered by focused offline tests; the historical Pi run did not qualify them | Verify two-source attribution on Pi and separately verify chart correctness (see short retest). |
| G19 | Offline fix verified; audible Pi check pending | Timer was marked due 0.46 s after its deadline; session returned to wake 62.8 s after setting. Playback success and exact cue timing were not recorded. | Idle open sessions now permit a cue; speech and playback still defer it. The inferred ~42 s delay was not an audible measurement. |
| G5 | Dispatch correction verified offline; live latency open | Batch 2 cited answers generally exceeded 4.5 s | Current public queries can skip the redundant route call; document agreement uses G15 when two local non-tabular sources are retrieved. External answer latency remains provider/voice dependent. |
| G20 | Offline fix verified; Pi replay pending | The Pi records did not retain a raw transcript or wake event for the empty turn | Exact wakeword-only ASR results are discarded; a wakeword followed by a question stays on the normal path. Verify on Pi without claiming the old audio cause was proven. |
| G21 | Medium | Spoken output too long and repetitive | Every document answer ends "That is from <file name>", reading raw names; 17.6-31.7 s for figures (2b, 3, 4) | None needed |
| G22 | Medium | STT on corpus terms | "Lumen Ford", "Moss Gate come", "Fern market", "breaking" | Keyterms did not help (G14) |
| G23 | Low | Dashboard Mute is speaker-only | Microphone stayed at 1.00; the owner expected otherwise | Label it, or add a microphone control |
| G24 | Low | Records | Interrupted turns lack first-audio timing and store the full answer as spoken text; whole-table locator "rows 2-13" | None |

**Next:** run the bounded Pi retest below after the owner installs 1.3.2. Do not infer Pi qualification from offline tests. **Still unqualified:** large-archive ingest, wake and false-wake rates, WER, acoustic latency, physical LED and display, Spotify, Home Assistant, publishing, and the official class benchmark.

### Batch 2 documentation corrections (2026-11-30)

Three clarifications from the original Batch 2 record: (1) the Pi's installed version at Batch 2 was 1.3.1, not the 1.2.0 still named in the old device row; (2) the 3/5/1 totals are for nine top-level steps, with step 2 aggregating 2a PASS and 2b PARTIAL; and (3) Batch 2 did not measure a 42-second audible timer delay. It logged the timer becoming due 0.46 s late and the session returning to wake later; cue playback was not logged and the owner could not identify when the heard chime occurred. The delay estimate is an inference only.

### Short Pi retest for the next release

Run these checks once the owner installs the release; no Pi result is claimed here:

1. **Readable Lumenford chart:** ask for the 2020-to-2025 change and peak year. Require 14→32 MWh (+18), peak 41 MWh in 2022, verified against the original chart pixels and exact page citation.
2. **Independent readable chart:** choose a different chart not used to tune G18/G15. Require an answer (not a blanket abstention), correct values verified from its original pixels, and the original page citation.
3. **Cross-document agreement:** ask for the two conflicting counts. Require both source-specific values, dates and citations; do not synthesize a reconciled value absent evidence.
4. **CSV regression:** repeat the Q4 corridor calculation (2,730 trips), check the contributing rows and the policy citation.
5. **Web latency smoke:** ask one current-information question and record acknowledgement latency separately from speech-end-to-first-substantive-audio, plus source/date. The 4.5 s p50 gate still needs its existing multi-turn sample; this single smoke does not qualify it.
6. **Timer audibility:** set a 20 s timer during an open, idle session. Confirm the Pi speaker cue within 1 s of due time; repeat while answer playback is active and confirm no overlap, then prompt delivery.
7. **Repeated wakeword:** in an open session say “Hey Swift”, then a real follow-up. Require no empty answer/no_speech turn or duplicate wake cue, while ordinary follow-up and barge-in remain functional.

### G19 offline correction (2026-11-29)

ME3's timer loop was inspected first: it maintains the timer and countdown display, then marks expiry; it has no audible completion cue to reuse. In ME4, the due-alert queue already retries on the 0.5 s clock tick. The defect was `Playback.idle_alert` rejecting every detector state except `wake`, although an open conversation waits in `speech` between turns. It now plays in that idle `speech` state and while wake-only, but defers during a detected user utterance, answer generation/playback, an acknowledgement, or shutdown. The due item stays queued while deferred; the existing quiet local-cue path prevents self-triggering, and the reply/barge-in playback path is unchanged.

Focused offline verification: **2 passed in 1.69 s** (idle wake, open idle conversation, active utterance/answer/player deferral, and the existing playback barge-in fence). This is software-only evidence: timer-to-sound delay and audibility still require a Pi check; the scheduler's 0.5 s tick is not a measured end-to-end alert latency.

### G20 offline correction (2026-11-29)

ME3's `WakeGate` admits wake audio only until activation, then forwards subsequent audio as ordinary conversation; it does not re-trigger on "Hey Swift" inside an open session. ME4 likewise keeps wake detection out of its active-session VAD, but strips an optional leading wake phrase from the finalized transcript so "Hey Swift, question" works. Reproduction showed that an exact "Hey Swift" transcript then became empty and produced a `no_speech` answer event. The Pi's Batch 2 records retained neither that transcript nor a wake event, so the hypothesis cannot be confirmed as the historical audio cause.

ME4 now closes and discards only an exact wakeword-only ASR result before emitting an answering event; it resumes the same conversation without an agent call or answer. A wake phrase followed by a question is unchanged. Focused offline checks: **2 passed in 1.29 s** (wake-only suppression, prefixed-question preservation, and the existing barge-in fence). The Pi replay remains necessary to confirm the observed live case.

### G18/G15 offline correction (2026-11-29)

Batch 2 confirms the Lumenford request was routed `data` → `agent`; the recorded OCR citation contains chart ticks, years and values in separate runs, but no original-pixel source. Source inspection confirmed the general agent loop can collect numbers across quotes without preserving series alignment, while G15's `ask_sync` path already checks chart answers against original page pixels. The exact spoken query/transcript was not retained, so the offline replay reproduces the recorded route and failure shape rather than claiming an exact audio replay.

Visual questions with a local visual/text match or ready visual retrieval now take G15's document verifier before data/router/agent dispatch, including computed chart questions. If original pixels do not support an answer, the turn abstains and drops OCR-only citations; an explicit authority-scoped web request combined with a local chart also abstains rather than mixing unverifiable sources. No chart/document answers are hardcoded. Focused offline verification: **4 passed** (Lumenford-style route preemption with a pixel citation, an independent OCR-only chart abstention, G15's unaligned-series rejection and grounded synthesis/citation checks). The existing CSV test nodes were attempted but could not initialize because the selected established venv lacks `python-pptx`; the table implementation was not changed. Live/Pi chart accuracy and multi-source visual comparison remain unqualified.

## Release 1.3.1: spoken acknowledgements (2026-11-29)

Tag `me4-capability-rc-3ca82a135356`, code-only SHA-256 `15c54a031f3d9d71a0b9b2a2af36b85eb1413a801a79a4fcb4393cbfa35f1ad6` (two builds and a fresh GitHub clone agree), full `e97f66a43cff578f5965bf37ac886069f439e2982069b65400e7de2547228818`. Install with `swift update`.

- **Chime:** wake only. The 1.3.0 slow-route chime is removed; it also left the answer's player open and empty during the search.
- **Phrases** (`voice_pipeline.ACKNOWLEDGEMENTS`): web and combined "Let me check that.", complex documents "Let me look through the documents.", agent and task "Let me work on that." Synthesized once per start through Aura in the background (72 characters, logged as `acknowledgement_cached`), kept in memory. A missing phrase is skipped and prepared for a later turn.
- **Reused from ME3** (`native_app.research_operation_with_ack`): work first, one phrase per turn, only if still running 0.65 s after the endpoint. Changed: cached audio instead of live TTS, and at least 0.15 s after the slow work starts, so a quick task says nothing.
- **Playback:** the phrase has its own player on the same echo-cancelled sink. An answer that is ready during it waits only for its end; barge-in stops both. Routing still comes first on web and agent turns, so the phrase starts no earlier than the router's reply (0.9-1.8 s in batch 1).
- **Timings:** `acknowledgement_ms`, `first_audio_sent_ms` (the answer), `answer_held_ms`. An interrupted turn's record has no acknowledgement timing.
- **Checked offline only:** focused modules 70 passed, 3 skipped, plus the recorded wake replay; concurrency, no overlap, quick work, uncached and barge-in (`test_speech_mcp`). The full suite was not rerun. Phrase audibility, AEC and real Aura caching need the Pi.

## Release 1.3.0 and Batch 2 (2026-11-29)

**Release.** Tag `me4-capability-rc-6f8cc8420666`, code-only SHA-256 `f4ae22e4de7d44fe11580ab8dde2e9dabffa46d49e79829900d134a0b3251ef6` on `57e7ecf065f2` (identical from two builds and a fresh GitHub clone), full `905d34b3a191924416e63b377106f7573bcd6500df8626f7ad9aa31da971e8da` (140 wheels). Published in `deploy/pi/release.json`. The Pi was not contacted. The owner installs it with `swift update`; `swift rollback` returns to 1.2.0.

**G15, live on the laptop, frozen `questions-r5.json` (hash checked), one run per arm.** OpenRouter $0.01333 of $0.02 (10 calls failing run and probe, 3 calls passing run). Evidence: `scratch/live-acceptance/g15-c5e1432.jsonl`, `g15-raw.jsonl`, `g15-fixed.jsonl`.

| Case | Round 5 (final; later targeted) | `c5e1432` | 1.3.0 |
| --- | --- | --- | --- |
| f04 | abstained; both dates quoted | clarify refusal | 2016 (2021 file, paragraphs 38–48) against 2017 (2017 file, page 9), disagreement stated: pass |
| q10 | abstained; "four", one file | clarify refusal | four (2021) against three (2017), Epidiolex named as the difference, both files cited: pass. It does not say Epidiolex was approved after the 2017 talk |
| q06 | 10 to 27, no peak | 10 and 27, no peak | 10 (2014), peak 36 (2018), 27 (2019), page 22 pixels: pass |
| Seconds / cost | f04 1.8, q10 4.9, q06 2.9 | 7.2, 6.0, 9.8 / $0.0090 | 2.5, 2.9, 3.7 / $0.0035 |

Fixes (`f716101`, `tests/test_g15.py`): a year that names a cited file is not an unsupported figure (comparisons only); a comparison asks for one short quote per file and drops one it cannot copy; a rejected chart series keeps the user's words instead of the router's rewording, which skipped the completeness check. Quote matching is unchanged. **Limits:** the fixes were written against these same three cases and each passed once, so this is not held-out evidence. Why the first q06 reply was rejected is unknown (it was not kept; the probe repeat was valid). After a failed comparison the router can still replace the document abstention with the generic clarify text.

**Regression.** First run at `f716101`: 480 passed, 5 failed, 1 skipped. The same 5 failed at `c5e1432` (that check reran the whole suite by mistake). Product defects fixed in `6f8cc84`: an authorized publish was not mentioned in its receipt; a repository edit did not name the repository; a task built from documents lost its sources (now kept, not read out); every goal over 80 characters became "Site build", so unrelated sites shared one repository name. Outdated wording and wake-cue assertions were updated; the recorded-wake test now requires exactly one cue per wake. Final run at `6f8cc84`: **485 passed, 1 skipped, 0 failed**, 0 non-loopback connections.

**Remaining gaps.** Substantive web latency (p50 5.08 s against 4.5 s in replay; C07 unmeasured); all speaker, cue, GPIO and volume behaviour on the Pi; live publish; everything in "Outstanding qualification". Primary objective: unfamiliar-document qualification and the official class benchmark.

**Batch 2 (owner present, about 20 minutes; observe only, stop after it).** Ask the owner only about physical outcomes.

| # | Do | Pass |
| --- | --- | --- |
| 1 | Upload an unfamiliar ZIP from a phone | inventory ≤ 60 s, first cited answer ≤ 3 min, 95% coverage ≤ 15 min |
| 2 | Exact fact, then an exact table figure from it | correct, file and locator cited, first audio ≤ 4.5 s |
| 3 | "Do the documents agree…" on two of its files | both attributed and cited, or an honest abstention |
| 4 | A chart trend over a year range (`ME4_VISUAL_ANSWERS=1`) | endpoints and peak from the page image, page cited |
| 5 | A fact it does not contain | abstains |
| 6 | C02 again: capital, then population | direct, then web with one attribution; "Canberra" carried over |
| 7 | C03 again: long story, interrupt with "Stop. What's two plus two?" | story starts, stops at once, record has `interrupted: true`, no Pipecat ERROR |
| 8 | C01 and a 20 s timer, speaking naturally over the cue | cue heard, no self-interruption, timer audible; change volume and mute once |
| 9 | C06 again | spoken acknowledgement, no chime after the wake; record `acknowledgement_ms`, `answer_held_ms`, first audio |

**Matched ME3 comparison (existing evidence only; do not rerun ME3).** Pair rows by task; none is a controlled same-hardware comparison, so report no speed-up.

| Task | ME3 evidence (read-only docs) | ME4 |
| --- | --- | --- |
| Direct one-sentence answer | pass; first PCM 4.74 s after text injection, no ASR (Phases 1–6 handoff) | C01 3.15 s from speech end on the Pi; Batch 2 #8 |
| Web research | answer cut off, citation lost; backend replay 8.28–12.30 s to packet | C06 12.08 s, dated and cited; Batch 2 #9 |
| Background build | acknowledgement about 4.5 s, task about 19.9 s, game did not work | C07 12.66 s to speech, task 3.9 s, browser test passed |
| Barge-in to silence | unavailable (software stop only; REPORT) | C03 stopped, owner-confirmed; software 8.7 ms; Batch 2 #7 |
| Pi audible latency, WER, class benchmark | unavailable (REPORT) | audible latency not acoustically measured, WER and official benchmark not run |

## Offline fixes after batch 1 (2026-11-29; checkpoint for Codex)

Commits on `main` after `6a090fb`. They are **not in a release yet**: the Pi still runs 1.2.0 (`dab8827acca5`). They are offline-verified only: focused suites passed (`test_agent_turn`, `test_speech_mcp`, `test_voice_pipeline`, `test_voice`, `test_agent_loop`, `test_contracts`, `test_research_time`, `test_photo_visual`, `test_tables`, `test_end_to_end`: 117 passed, 2 skipped, 0 non-loopback connections). The full suite was not run.

| Commit | Gap | Change | Verified by | Still needs |
| --- | --- | --- | --- | --- |
| `1d9d803` | G1 | `decision()` accepts direct answers up to 3,000 characters (`MAX_DIRECT_ANSWER`; clarify stays at 600). The router prompt asks for at most about 250 words for a story, poem or explanation, and the router gets `ROUTE_MAX_TOKENS` = 2,048 (the 30 s timeout now applies up to 2,048 tokens). Cause in C03 not confirmed: the 600-character cap and the 1,024-token cut-off would each reject such a reply, but the reply was not kept. | `test_a_long_creative_direct_answer_is_kept_and_a_long_clarify_is_not` | a live check that the router writes the story in `answer` and streams it (about $0.001), then Pi |
| `1d9d803` | G2 | `VoiceApp.turn` wraps `turn_steps`. A cancelled turn logs its record once, with `interrupted: true` and whatever it reached: transcript, result, spoken text and timings. If it was cancelled during routing, the record has no result. | the barge-in test in `test_speech_mcp` asserts the interrupted record | Pi barge-in |
| `f57ecac` | G5, part 1 | When the router picks `web`, `combined` or `agent` (`agent.SLOW_ROUTES`, through the new `on_route` callback) and nothing has been spoken, the hands-free pipeline plays a 0.24 s locally generated chime (`voice_pipeline.CUE`, a `Cue` DataFrame, so a barge-in drops it). It is timed as `timings.acknowledgement_ms`; `first_audio_sent_ms` still means the answer. It doesn't use the TTS queue, which is what made the removed spoken "Let me check." slow (p50 2.95 s, +0.66 s on the answer). | `test_a_slow_route_plays_the_local_chime_before_its_answer_and_a_direct_one_does_not`; the documents-route tests still play exactly the answer | Pi: hear it; check it does not trigger barge-in through the echo canceller; expect `acknowledgement_ms` ≈ routing time (0.9-1.8 s in batch 1), against the 1.2 s p50 gate |
| `0a7931f` | G3 | `spoken()` for cited answers only: removes bracketed groups holding IPA, slash IPA, "ⓘ" and `[n]` markers; a line break becomes a sentence end; adds a period before the citation; names sites without `www.` or a language label (`spoken_host`); names each site once. Quotes in `sources` stay verbatim. Direct answers are untouched, because their text must match what already streamed. | `SpokenCitationTests` in `test_voice.py` with the exact C02 strings; existing citation tests unchanged | Pi listen |

- **Release.** To get these fixes onto the Pi, run the GitHub-first release workflow (AGENTS.md):
  - build a code-only bundle on `57e7ecf065f2` (no requirement files changed);
  - tag `me4-capability-rc-<rev>`;
  - update `release.json`.

  Then the owner runs `swift update`. Acceptance on the Pi: repeat batch 1's C01, C02, C03 and C06, and listen for the chime.

## G4/G5 laptop qualification (2026-11-29)

- **G4 promoted on the laptop.** The earlier candidate lost the referent in C02. The router now follows ME3’s bounded-context policy: answer widely known stable facts directly, verify changing facts, and clarify ambiguous references. For a web follow-up after an answered direct turn, the same router call can select a short verbatim public subject from the previous reply. A missing or invalid subject produces a clarification. The frozen C02 pair used the actual “Canberra” answer to scope the population query and returned an exact quote and URL from synthetic evidence. All five live route checks passed, including the Jane Austen transfer, explicit official-source request and latest-news control. Those last two web checks qualified routing only. Seven OpenRouter calls cost $0.00320 including one repeated router call after a replay adapter error. Zero Tavily credits or Deepgram calls. The task-routing candidate remains experimental.
- **G5 web selector promoted.** Over four paired replays using fixed Tavily batches, both efforts returned three answers with exact quotes, URLs and dates and abstained on the unsupported case. Each arm used five selector calls and the same search rounds. Median verification dropped from 1.49 s to 1.00 s. Completion tokens fell from 790 to 169 and OpenRouter cost fell from $0.00156 to $0.00063. Production web quote selection now uses `minimal`. Search limits, freshness checks and citation verification are unchanged.
- **Substantive latency remains open.** The full laptop speech harness stalled before producing a timed turn. In the segmented replay, the production coordinator emitted the local chime frame and live Aura returned the first substantive PCM. Ten turns used recorded search duration: one captured Tavily result and nine synthetic responses. Chime enqueue p50 was 1.14 s. Substantive first-PCM p50 was 5.08 s, with 0/10 at or below 4.5 s. The captured C06-style turn took 1.71 s to enqueue the chime and 11.59 s to receive first PCM, including 5.50 s of search. Batch 1 C06 took 12.08 s to first substantive audio and had no chime. The historical comparison used a different search snapshot and measurement boundary. End-to-end playback, C07 latency and Pi timing remain unverified.
- **Verification and usage.** 49 focused tests and 68 subtests passed with zero non-loopback connections. Live qualification used $0.02459 across 53 OpenRouter calls and 2 Tavily credits. Aura reported 893 characters on successful requests. The 980 submitted characters including a disconnected request imply an upper list-price estimate of $0.02940. Raw captures and the rejected router adjustment are local in `scratch/g4g5-live/`.

### G5 offline dispatch correction (2026-11-30; local, no provider/Pi)

Batch 2 and prior traces show three different cases. Direct stable answers are streamed from the G4 routing completion itself; C02's 2.68 s direct turn is model generation/voice delivery, not a second route-then-answer call, so no safe offline call can be removed there. Plain document facts already use `fast_documents`; B2-2a still routed (the transcript recorded “Lumen Ford” for Lumenford, a possible but unconfirmed cause), and B2-2b joins a policy statement with a CSV calculation, which remains a genuine multi-source task. G5 web selection is already minimal; freshness checks and quote/source validation must remain.

Two narrowly qualified dispatch changes avoid serial work where the request already states enough:

- A clear currentness cue (`latest`, `current`, `today`, etc.) goes directly to the existing web research pipeline only when there is no conversation history, local-document match/cue, visual request, computation, comparison, or task/repository intent. It skips the preceding route-model completion but keeps the existing Tavily searches, freshness logic, quote selection, citation checks, error/abstention behaviour, and `on_route` acknowledgement.
- An explicit document-agreement request goes directly to G15's attributed `ask_sync` verifier only when retrieval finds at least two distinct non-tabular files. It makes one grounded comparison call rather than routing to the general tool loop. If G15 abstains, ordinary routing remains available. Requests involving CSV/XLSX, calculations, public evidence or conversation context do not take this shortcut.

Forty-run offline dispatch timing (real FTS lookup, provider endpoints stubbed; not end-to-end latency): local arithmetic p50/p95 **0.019/0.043 ms**; plain-document dispatch **0.893/1.102 ms**; two-file agreement dispatch **0.764/1.233 ms**; current-web dispatch **0.617/0.827 ms**. Each optimized document/web route made zero router calls and one answer/research call; local arithmetic made no model or research call. Historical routed calls cost about 0.9–1.8 s before slow work; that is a projected saving for eligible requests, not a newly measured provider saving. The captured B2 web result was 12.7 s, with two Tavily credits; live answer latency and quality remain to be requalified.

Focused verification: **65 passed, 56 subtests, 1 existing Pipecat deprecation warning** across agent routing, G15, selected CSV calculations/abstention, web freshness, voice streaming, acknowledgements, and barge-in. `requirements-test.txt` and the existing `requirements-handsfree.txt` were installed into the ignored project-local `.venv` so the CSV and Pipecat checks ran. No tracked requirements or application environment files changed. No paid calls or Pi access. Remaining G5 limits: the 2.5 s direct target and 4.5 s cited-answer p50 need live model/voice evidence; contextual follow-ups and mixed document/web/computation deliberately remain on the router/agent paths.

## G6–G8 and Pi speaker controls

`swift configure --devices pi` selects the physical RGB LED and TM1637 backend. `--devices simulated` restores simulation. Configuration reports the BCM wiring and GPIO group step. Offline configuration tests passed. The Pi wiring, permissions and physical LED/display remain to be verified. Wake acknowledgement uses a short local cue through the Pipecat playback processor. Timers and alarms use distinct local sounds, wait for voice playback to finish, and pause idle wake detection during the alert and its short audio tail. Alerts due while Swift is stopped keep the existing missed-schedule behavior.

System → Pi speaker sets volume or mute through WirePlumber and displays the physical sink readback. With AEC configured it resolves the hardware sink behind Swift’s echo-cancel route. The control requires a PipeWire speaker. Focused offline replay covered wake audio, existing barge-in, timer/alarm dispatch, authenticated volume requests and mixer readback with doubles.

Batch 2 physical checks are to hear the wake cue while speaking naturally, verify no false wake or interruption and confirm real barge-in, let one timer and one alarm fire including an alert deferred during speech, adjust volume and toggle mute/unmute while listening, and confirm the RGB LED and TM1637 operate in physical mode.

## G15 document intelligence checkpoint

Offline replay used the frozen Round 5 development corpus and its existing index. The decisive older page for q10 was absent from the top eight and moved to rank 2 with a single cross-file FTS lookup on shared named entries. The lookup took about 1.0 ms on the laptop. Both sources for f04 were already in the evidence window. Explicit agreement questions now use attributed synthesis and require verified quotes from two files.

The q06 chart already ranked first. Its text lists years and values in separate runs. For chart trend questions over a stated year range, the opted-in visual path now asks for all values from the original pixels, rejects incomplete series and computes the endpoints and interior extrema in code. The original-page citation is retained. Focused offline tests verify these mechanics with model doubles. Live pixel reading and comparison wording still need verification.

Next live gate, pending authorization: rerun only q10, f04 and q06 against the retained Round 5 baseline. Require both attributed document claims, the correct chart peak and endpoint, and exact original locators. Budget up to $0.02 OpenRouter for two text answers with their existing verifier retries and one visual answer. No official benchmark data was used to tune these changes.

## Pi cleanup and root cause of the unintended start (2026-11-29)

**Symptom.** After a reboot the old Baseline 2 runtime was running again: one dashboard child at about 210% CPU for 47 min, 71.4 °C, fan 8,169 RPM, load 2.0.

**Root cause, from that boot's journal.**
1. Linger is on for the owner, so systemd starts `user@1000.service` at boot with no login.
2. That user manager starts `default.target`.
3. Baseline 2's units carried `[Install] WantedBy=default.target`, and the links in `~/.config/systemd/user/default.target.wants/` still existed. Baseline 2's `setup.py install` enabled them, and the owner's earlier disable had not removed them. The journal keeps only the current boot, so why it didn't stick cannot be shown.
4. At 12:28:21 all three units started.
5. The dashboard then resumed the unfinished 700 MB `site-360.zip` import (phase `indexing`) by itself, inside its own cgroup: OCR and BGE ran on every start. This confirms the leading hypothesis recorded for Baseline 2.

No system unit, timer, cron entry, desktop autostart or PipeWire drop-in was involved.

**Remediation.**
- `systemctl --user disable --now` on the three units removed the boot links.
- The current release closes both causes:
  - its services have no `[Install]` section, and the `me4.target` is enabled only by `setup.py boot on`;
  - `install` removes legacy links and never enables anything;
  - a start never resumes an import; it shows "Import paused" until **Resume**.
- Running the old `57e7ecf065f2` `setup.py install` again would re-enable boot. Use `rollback` from the current release instead, which never enables boot.

**Cleanup.** Root filesystem 20.3 → 13.5 GiB used. ME4 files: `~/swift-me4` 3.5 GiB → 1.3 GiB; ME4 scratch 4.7 GiB → 1.2 MiB.
- **Removed:**
  - four superseded releases with their bundles, candidate configurations and backups;
  - all bundle tarballs, including the redundant 57e7 one;
  - staging folders;
  - the old scratch deployment `run.kJ1zvI5j` and the backup that depended on it;
  - rehearsal, upgrade-preflight and smoke folders;
  - the site-360 import and a small test upload, with their upload records, so the active index falls back to the configured `ME4_DB`;
  - the room and AEC recordings and the physical-voice run;
  - scratch copies of credentials;
  - stale acceptance logs.
- **Copied to the laptop first:** the unique evidence, credentials excluded, went to the ignored `scratch/pi-cleanup-20261129/` with a SHA-256 manifest. The 92 recordings were already byte-identical in `scratch/voice-ab/recordings/`. Both test corpora are on the laptop with matching SHA-256: `site-360.zip` in `scratch/document-scale/zips/`, `Harbor field packet.zip` in `scratch/pi-document-qualification/zip-workflow/bundle/`.
- **Kept and verified:**
  - credentials (`~/.config/me4-voice/credentials/`, five files);
  - release `57e7ecf065f2` (`SHA256SUMS` passes) and its environment `venvs/0cd02c79fa39`;
  - BGE, tessdata, and the wake and VAD models (`wake.sha256` passes);
  - the GitHub MCP binary;
  - the staging checkout `~/swift-me4/src`;
  - the document index, jobs and device databases (`quick_check` ok);
  - the voice-turn log.
- **The dashboard's TLS CA moved.** It was only in the deleted scratch folder. It is now `~/.config/me4-voice/tls/ca.pem` (+ `ca.key`, owner-only), and the current server certificate verifies against it. The site-360 large-corpus gate (ACCEPTANCE step 5) now needs the ZIP uploaded again.
- ME1–ME3, other projects, `~/.cache` and OS services were not touched.

**Reboot verification.** The owner rebooted at 14:33 (boot `211cc464`).
- At 32 s, with the desktop autologin session (`lightdm-autologin`) and a tty1 login already present, there were 0 `me4*` units, 0 boot links, 0 Swift processes, and no `me4` line in that boot's journal.
- At 160 s the same held. Nothing listened on 8765, and no `pw-record` or `arecord` ran.

| Pi state | Before cleanup (running Baseline 2) | After cleanup and reboot |
| --- | --- | --- |
| Swift processes | 1 import child at about 210% CPU, plus dashboard and worker | 0 |
| CPU | load 2.0 | 99.9% idle, load 0.19 |
| RAM used | 22% for the import child alone | 454 MiB of 4,049 MiB |
| Temperature, fan | 71.4 °C, 8,169 RPM | 45.5 °C, fan off |
| Throttling, kernel errors | `0x0`, none | `0x0`, none |
| Root filesystem used | 20.3 GiB | 13.5 GiB |

Release `1549fb1d588d` was then staged from GitHub on the Pi (since superseded by `153c8a96e48b`, Swift 1.0.0). The bundle SHA-256 matched and all 125 files passed `SHA256SUMS`. It is not installed or started.

## Pi live acceptance, batch 1 (2026-11-29, Swift 1.2.0)

Ten spoken commands on the reference Pi 5 (release `dab8827acca5`, hands-free through the echo canceller, Harbor test documents, simulated device backend). Each was observed in the voice log (`var/log/voice-turns.jsonl`), the journal, the task database and the device database, with nothing changed between commands. Evidence is in [evidence/pi-live-batch1.json](evidence/pi-live-batch1.json); raw captures are in `scratch/acceptance/live-batch1/`. "Software" means what Swift logged; "physical" means what the owner heard or saw. Spend was OpenRouter $0.0186 and 4 Tavily credits.

| # | Command | Route | First audio | Software | Physical | Status |
| --- | --- | --- | --- | --- | --- | --- |
| C01 | "Hey Swift … What can you help me with?" | direct | 3.15 s | wake detected, answered | answer heard; **no wake acknowledgement** | PARTIAL |
| C02 | capital of Australia, then "how many people live there?" | web, web | 6.4 s, 6.2 s | follow-up resolved without a second wake | heard; **citation domains and IPA markup spoken** | PARTIAL |
| C03 | long story, interrupted: "Stop. What's two plus two?" | control, direct | 3.5 s | barge-in, speaker stop 8.7 ms, recovered | stopped at once, no stale audio, "four" heard; **story request answered with the clarify refusal** | PARTIAL |
| C04 | "Turn the light green." | action | 1.08 s | receipt `set_color green`, simulated | no LED change (backend simulated) | PASS (software); physical UNTESTED |
| C05 | "Set a timer for 20 seconds." | action | 0.94 s | fired on time (+0.17 s) | **nothing audible at expiry** | PARTIAL |
| C06 | "Latest news about the Raspberry Pi 5?" | web | **12.1 s** | dated, cited (engadget, 2026-11-22) | heard | PARTIAL |
| C07 | "Build a simple one-page website about the Kestrel-64 relay." | agent → task | **12.7 s** | task completed in 3.9 s, browser test passed, not published | heard; **confirmation repeated itself** | PARTIAL |
| C08 | "How's that website task going?" | task_status | 1.13 s | correct status, local | heard | PASS |
| C09 | "How long must the Kestrel-64 relay cool before reset?" | documents | 2.90 s | "73 seconds", handbook page 2 | heard | PASS |
| C10 | absent fact (mounting-bolt torque) | documents | 4.00 s | abstained, no invented figure | heard | PASS |

Targets for comparison: transcript finalized ≤ 0.8 s p50 (measured 0.16–0.28 s, and 0.80 s once right after a barge-in); first audio ≤ 2.5 s for direct answers and ≤ 4.5 s for cited ones. No turn logged an error. The journal had one ERROR/WARNING pair at the barge-in. Temperature was 46–51 °C; throttling was not recorded.

### Failures and suspected code locations

1. **A long creative request is refused** (C03). The dashboard showed "I could not choose a reliable source. Try naming the document or public topic." This is the fallback at `src/me4_voice/agent.py:716-718`, used when `decision(completion, …)` returns `None`, meaning the router's structured reply was rejected. Most likely the router put the whole story in its direct-answer field and that reply was truncated or failed `decision()`'s validation (`agent.py:236-300`). The interrupted turn also left **no record in the voice log** (`voice_server.py`, around lines 630-710 and the barge-in path), so its route and cost are not recorded.
2. **Spoken citations and verbatim quotes** (C02, C06). `voice_server.py:222-237` (`spoken_text`) appends "That is from <hostname>" for up to two sources, without removing duplicates ("en.wikipedia.org and en.wikipedia.org"). Web answers are verbatim page quotes, so markup such as IPA and "ⓘ" is spoken. A general fact (capital of Australia) was routed to web instead of direct.
3. **Slow cited web and agent answers** (C06 12.1 s, C07 12.7 s, C02 6.4 s, against 4.5 s). Research took 11.1 s, with 2 searches and 3 model calls including 748 reasoning tokens. Cited answers are not streamed (`streamed_sentences` 0). The task acknowledgement waits for the full agent run before speaking.
4. **No wake acknowledgement** (C01). There is no earcon or chime in `voice_server.py`, `wake.py` or `speech.py`, and the LED is simulated, so nothing shows that "Hey Swift" was heard.
5. **A finished timer is silent** (C05). `devices.py` `tick()` (around line 420) only records a dashboard event and drives the display and LED, both simulated here. Nothing is spoken or played through the speaker.
6. **Physical LED and display can't be reached from setup** (C04). `ME4_DEVICE_BACKEND` is unset, so `devices.py:205` picks the simulated backend. `swift setup` and `swift configure` neither detect nor offer the GPIO hardware or the `gpio` group.
7. **Redundant task confirmation** (C07). The agent's sentence and the fixed text from `agent.py:574-584` are both spoken, then a citation.
8. **A stopped playback is logged as an error** (C03). Pipecat logs `ERROR Playback#0 exception (asyncio/streams.py:172)` and then `WARNING … ErrorFrame (fatal: False)` when barge-in stops playback (the `voice_pipeline.py` playback processor writing to a closed `pw-play` pipe).
9. Minor: the status answer reads the task goal cut off mid-sentence and says "1 files" (C08). `document_matches` is 0 on a cited document answer (C09). STT gives "Kestrel-64" and "Kestrel-sixty four" inconsistently (C09, C10). The abstention (C10) is generic and does not offer a web search.

### Not covered by batch 1

These need batch 2 or need the owner present:
- publishing the site (a public GitHub repository; needs approval, and its name `swift-build-a-simple-one` should be fixed first);
- physical LED and display (needs `ME4_DEVICE_BACKEND=pi`);
- Spotify and Home Assistant (not configured);
- an unfamiliar ZIP upload;
- the large-archive ingest;
- the lifecycle resource gates;
- the wake rate and false-wake counts.

## Gap register (all observed issues)

"Confirmed" means seen in logs or code during the batch; "hypothesis" is the likely cause, still to reproduce offline.

| ID | Area | Issue | Evidence | Code location | Root cause |
| --- | --- | --- | --- | --- | --- |
| G1 | Conversation | A long creative request ("tell me a long story") is refused with the clarify text | C03, dashboard | `agent.py:716-718`, `decision()` at `agent.py:236-300` | Fixed offline in `1d9d803`; Confirmed: `decision()` returned `None`. Hypothesis: the router put the story in its direct-answer field and the reply was truncated or failed validation |
| G2 | Observability | An interrupted turn leaves no voice-log record (no transcript, route or cost) | C03 | `voice_server.py` turn logging (around lines 630-710) and the barge-in path | Fixed offline in `1d9d803`; Confirmed |
| G3 | Speech output | "That is from <hostname>" is spoken after cited answers, duplicated for two sources from one site; verbatim quotes carry IPA and "ⓘ" markup into speech | C02, C06 | `voice_server.py:222-237` (`spoken_text`) | Fixed offline in `0a7931f`; Confirmed |
| G4 | Routing | A general-knowledge fact (capital of Australia) goes to web search | C02 | router prompt in `agent.py` | Fixed and replayed on the laptop. Pi qualification remains open. |
| G5 | Latency | First audio 12.1 s on a cited web answer, 12.7 s on a task acknowledgement, 6.2-6.4 s on simple web answers, against 4.5 s; direct 3.15 s against 2.5 s | C01, C02, C06, C07 | web route in `research.py` and `agent.py`; no streaming for cited answers (`streamed_sentences` 0) | Chime acknowledgement in `f57ecac`; substantive latency open; Confirmed: 2 searches, 3 model calls and 748 reasoning tokens in C06; routing alone 0.9-1.8 s |
| G6 | Feedback | No audible or visible cue on "Hey Swift" | C01 | no earcon in `voice_server.py`, `wake.py`, `speech.py` | Confirmed (by design since the spoken acknowledgement was removed) |
| G7 | Devices | A finished timer or alarm makes no sound | C05 | `devices.py` `tick()` (around line 420) | Confirmed: only a dashboard event and display/LED output |
| G8 | Devices and setup | The physical LED and TM1637 display cannot be enabled from setup | C04 | `devices.py:205`; `deploy/pi/swift.py` setup and configure | Confirmed: `ME4_DEVICE_BACKEND` unset, nothing detects or offers GPIO |
| G9 | Tasks | The task confirmation repeats itself (agent sentence plus fixed text plus citation) | C07 | `agent.py:574-584` | Confirmed |
| G10 | Tasks | A new site's repository name is cut from the request (`swift-build-a-simple-one`, public) | C07 task record | site-task naming in `agent.py` / `site_task.py` | Confirmed; must be fixed before any publish test |
| G11 | Voice pipeline | A normal barge-in stop is logged as a Pipecat ERROR plus a WARNING | C03 journal | playback processor in `voice_pipeline.py` | Hypothesis: a write to a closed `pw-play` pipe surfaces as an ErrorFrame |
| G12 | Wording | Status reads the task goal cut off mid-sentence and says "1 files"; the abstention is generic and offers no web search | C08, C10 | `task_status.py`, `agent.py` | Confirmed |
| G13 | Records | `document_matches` is 0 on a cited document answer | C09 | turn record fields in `agent.py` | Unclear field semantics |
| G14 | STT | "Kestrel-64" and "Kestrel-sixty four" are transcribed inconsistently | C09, C10 | Deepgram keyterms (`index_keyterms` in `voice_server.py`) | Hypothesis: the keyterm list does not normalise numerals |
| G15 | Documents (earlier) | Cross-document contradictions and some chart questions come back partial or missing | BENCHMARK Round 5 | `grounded.py`, `visual.py` | Recorded in Round 5 |
| G16 | Installer (2026-11-29) | Setup took 10+ minutes because the regression suite ran on the Pi; fixed in 1.0.1. Files were outside the project folder; fixed in 1.1.0. Data was in scratch; fixed in 1.2.0 | STATUS | `deploy/pi/setup.py`, `deploy/pi/swift.py` | Fixed. The 1.2.0 data copy has run once on the Pi (owner's update), with no failure reported |
| G17 | Dashboard | The certificate warning appears on every new device unless `var/config/tls/ca.pem` is imported; the TLS certificate names the address at init time, so a Wi-Fi change gives a name mismatch | owner | `deploy/pi/setup-lan-tls.sh` | Confirmed |

## Backlog for Codex (prioritized, with acceptance criteria)

Venue: **offline** (laptop, no providers: recorded replies, doubles, unit tests), **live** (laptop with providers, within an approved budget), **Pi** (the owner present, physical confirmation).

1. **G1 + G2: long and creative answers, and logging every turn.**
   - Offline: record a router reply for "tell me a long story about lighthouses" (one live call, about $0.001, or construct it from the schema), and find the exact `decision()` rejection.
   - Accept: the request returns a spoken story (streamed direct answer) and never the clarify text. Every turn, including an interrupted one, writes a voice-log record with route, cost and `interrupted: true`. Add tests in `test_agent_turn` and `test_speech_mcp`.
   - Venue: offline, then a 2-utterance Pi check.
2. **G5: latency of cited, web and agent turns.**
   - The local chime and lower-effort web selector are in place. The substantive latency target remains open. Compare verified-answer delivery and search time during the next latency qualification.
   - Accept, on the recorded C02, C06 and C07 inputs: acknowledgement first audio ≤ 1.2 s p50 and ≤ 2.0 s max; cited web first substantive audio ≤ 4.5 s p50 (live, n ≥ 10); no unverified figure ever spoken (the SpeakGate tests stay green).
   - Venue: offline for the structure, live for the timings, Pi for confirmation.
3. **G3 + G4: natural spoken answers.**
   - Speak one attribution such as "according to Wikipedia", de-duplicated, and strip IPA, "ⓘ", bracketed pronunciations and markup from the spoken text only (the cited quote stays verbatim in `sources`). Keep stable general knowledge on `direct` in the router prompt.
   - The laptop tests and live router replay passed. Confirm on the Pi that C02 answers the capital directly and speaks the contextual population answer with one attribution.
4. **G6 + G7 + G8 and speaker controls.** The implementation passed focused laptop checks. Complete the Batch 2 physical checks listed in “G6–G8 and Pi speaker controls” above.
5. **G9 + G10 + G12.** Offline implementation now uses the task receipt as the confirmation, derives a short site title and repository name from the subject, defaults new repositories to private, and reports verified artifact counts with the correct singular or plural. An unsupported document answer can offer a public lookup without starting one. The remaining live gate is an owner-approved publish to a named repository and verification of the resulting artifact. Private GitHub Pages requires a plan that supports it.
6. **G11, G13, G14.** Focused offline checks passed. Playback treats pipe closure and process exit during an intentional stop as normal. The recorded `document_matches` counts distinct filenames from the router probe and verified citations, including answers that bypass the router. Nova-3 keyterms retain canonical indexed identifiers. Final transcripts resolve known spelling and numeral variants to those identifiers and retain the original text when changed. Batch 2 should replay C03 barge-in and C09/C10 with a spoken model identifier, then inspect the journal, transcript and cited-turn record.
7. **G17.** Optionally reissue the TLS certificate with the current address from `swift configure`. Venue: offline and Pi.

## Outstanding qualification (not yet done; none of it may be claimed)

| Area | Done | Pending | Venue |
| --- | --- | --- | --- |
| ME3 capability parity | Batch 1: wake, follow-up, barge-in (physically confirmed), timer and LED (software, simulated), web with citations, background task and status | Wake rate ≥ 9/10 and 0 false wakes in 5 min; speech-end to transcript p50 over ≥ 20 turns (batch 1 showed 0.16-0.28 s); WER ≤ 10%; music (Spotify); smart home (Home Assistant); physical LED and display; alarms and reminders; 5 min of combined conversation | Pi with the owner |
| ME4 document intelligence | Laptop Rounds 3-5 (BENCHMARK); Pi batch 1: one cited answer and one abstention on the Harbor set | Unfamiliar ZIP from a phone (inventory ≤ 60 s, first cited answer ≤ 3 min, 95% coverage ≤ 15 min); exact table figure; two-document question; mixed documents-and-web question; visual (chart and slide) answers on the Pi | Pi |
| Large-file ingestion | Laptop only (2,313 pages in 592 s) | 668 MiB, 1,553-file `site-360` archive on the Pi (laptop copy `scratch/document-scale/zips/site-360.zip`, SHA-256 starting `005481b3`): first cited answer ≤ 3 min, ≥ 95% coverage in 15 min, dashboard ≤ 1.2 GiB, no OOM, pause and resume | Pi |
| Combined reasoning and tasks | Laptop live GitHub lifecycle (evidence/live-github-qualification.json); Pi: one site task built and tested | Publish (approval; G10 first); GitHub MCP read on the Pi; a SIGKILL mid-task resume on the Pi | live, Pi |
| Lifecycle and resources | Reboot leaves Swift stopped (verified 2026-11-29, Baseline 2 cleanup); 1.2.0 ready in 1.6 s | Ready-idle CPU ≤ 5%; after `swift stop` no process and the USB devices are free; laptop-independent operation from a phone; restart keeps corpus, conversation, tasks and spend | Pi |
| Class RAG benchmark | Dev packs and independent ViDoRe V3 packs on the laptop; `crb run --smoke` 30/30 | Pi smoke, Pi ingest time per class pack (≤ 3,300 s), memory and thermals, and the **official run**: not started. It needs the owner's authorization, the teaching team's `CRB_JUDGE_KEY`, about $1.4-1.9 of budget and the 1.2 GB pack download (BENCHMARK, "Remaining gates") | Pi, official |
| Raspberry Pi 4 | nothing | everything | Pi 4 |

## Continuity

- **Repository.** `main` on GitHub holds everything listed here. Releases are tagged `me4-capability-rc-<rev>`; the newest is `dab8827acca5` (1.2.0), with intermediate tags for 1.0.1 (`06b7726b1635`), 1.0.2 (`8db7605dd637`), 1.1.0 (`94b9fceb05b2`) and 1.1.1 (`480999535a4a`). Commits after the 1.2.0 tag change only documentation and evidence. `me3-voice-agent/` is graded and read-only.
- **Laptop working copies.** The owner's laptop uses a `main` worktree at `~/worktrees/me4-main`. The root checkout `~/ai231` carries unrelated uncommitted changes that are not Swift's; leave them alone.
- **Local evidence (ignored, owner's laptop).** `scratch/EVIDENCE-MANIFEST.md` lists every raw store. Batch 1: `scratch/acceptance/live-batch1/` (per-command captures, `results.jsonl`, `MANIFEST.sha256`). Pi cleanup copies: `scratch/pi-cleanup-20261129/` (with `MANIFEST.sha256`). Earlier live runs: `scratch/acceptance/`, `~/benchmarks/`. Test corpora: `scratch/document-scale/zips/` (site-360) and the Harbor ZIP.
- **Test fixtures and assets.** `scratch/framework-ab/assets.env` sets `ME4_TEST_PI_ASSETS` (BGE, tessdata, wake models) and the other optional test variables. The Python env used for laptop tests is `scratch/envs/release-x86`. uv 0.13.7 is in `~/.local/share/me4-tools/` (`uv.env`) for building the full bundle.
- **Live-test method.** Batch 1 used a read-only watcher: mark the voice-log byte offset and time, then after each utterance read the new voice-log records, the journal (`journalctl _SYSTEMD_USER_UNIT=me4-pi-lan.service`; `journalctl --user` shows nothing on this Pi), `var/data/jobs.sqlite` and `var/runtime/data/devices.sqlite`. Ask the owner only about physical outcomes.
- **Open tasks** are the backlog above and the gates in "Outstanding qualification". Nothing is half-done in code.

## Rules for the next agent

- **Authorization comes from the owner, per action class:**
  - Pi contact, SSH or deployment, only after the owner confirms the Pi is reachable;
  - any paid inference beyond an approved ceiling;
  - the official benchmark;
  - writes to GitHub other than the owner's named test repository;
  - pushes;
  - sending confidential documents to a provider.
- **Spend.** Every OpenRouter call goes through one cumulative ledger. Set `ME4_BENCH_LEDGER` and `ME4_BENCH_BUDGET_USD` as a cumulative ceiling, never reset per experiment. Bound retries and runtime.
- **Secrets.** Keys live in owner-only files (`configs/*.local.env` on the laptop, `~/.config/me4-voice/credentials/` on the Pi). Never print, source into a shell, commit or log them. Inspect key names only.
- **Git.** GitHub-first: push and tag, then the Pi builds from the tag. Never force-push. Never modify `me3-voice-agent/` (graded, read-only). The repository is public, so scan a push range for secrets and private details first.
- **Evidence.** Label every number `pi`, `pi_replay`, `live`, `offline` or `official_benchmark`. Never call ME4 physically qualified, or claim Raspberry Pi 4 support, without that hardware run. Record results in [STATUS.md](STATUS.md), decisions in [DECISIONS.md](DECISIONS.md), and curated numbers in [evidence/](evidence/).

## Mandatory acceptance gates, in order

Each gate has a procedure in [../deploy/pi/ACCEPTANCE.md](../deploy/pi/ACCEPTANCE.md) or [../deploy/pi/UPGRADE.md](../deploy/pi/UPGRADE.md). Its session budget is OpenRouter $0.30, Deepgram $1.00 and Tavily 15 credits, which the owner must approve. Any FAIL in gates 1–4 means rollback (`swift rollback`) and triage.

**The owner installs, configures and starts Swift personally**, to prove the documented procedure works without an agent. The agent may prepare a checkout but must not install, initialize, configure or start Swift, and must not restart the old Baseline 2 deployment, until the owner confirms that setup and startup are complete.

1-3. **Done (2026-11-29).** The owner installed and started Swift 1.2.0 personally; `swift status` reported "Ready in 1.6 s; voice: listening for Hey Swift; everything configured is connected" and `swift doctor` passed (keys accepted, models verified, everything inside the folder). Live batch 1 (below) exercised voice, actions, web, tasks and documents.
4. **Lifecycle, resources and laptop-independent operation** (ACCEPTANCE steps 1a and 1b).
   - The five states: stopped, initializing, ready and idle, active, stopped again. Ready-idle Swift CPU ≤ 5% of one core; after stop no Swift process remains and the USB audio devices are free; temperature returns towards the stopped baseline.
   - A reboot leaves Swift stopped, with boot start off.
   - With the laptop off, a phone runs one document turn, one web turn and one upload. `ss -tnp` shows only provider hosts.
   - `swift restart` keeps the corpus, conversation, tasks and spend.
5. **Dashboard and an unfamiliar document set** ([SETUP.md](SETUP.md#testing-with-an-unfamiliar-surprise-document-set)).
   - A fresh ZIP that was never indexed is uploaded from a phone browser.
   - Targets: inventory ≤ 60 s, first cited native answer ≤ 3 min, 95% native coverage ≤ 15 min. Record OCR and BGE throughput.
   - Questions cover a fact and a follow-up, an exact table figure, two documents, an absent fact (it must abstain), and a mixed documents-and-web question.
6. **Large-archive ARM64 ingestion and resources** (ACCEPTANCE steps 5 and 6).
   - Upload the 668 MiB, 1,553-file `site-360` archive again (removed from the Pi in the 2026-11-29 cleanup; the laptop copy is `scratch/document-scale/zips/site-360.zip`). Baseline 2 failed here; Baseline 3's fixes are untested on the Pi.
   - Gates: first cited answer ≤ 3 min, ≥ 95% coverage in 15 min, dashboard ≤ 1.2 GiB and no OOM, a restart pauses the import and **Resume** continues it from its checkpoints.
   - Combined load: 5 min of hands-free conversation plus a site build during enrichment.
7. **Physical voice and peripherals** (ACCEPTANCE step 3).
   - Wake "Hey Swift" ≥ 9/10 with 0 false wakes in 5 min.
   - Speech end to transcript ≤ 0.8 s p50.
   - First audio: direct ≤ 2.5 s, cited ≤ 4.5 s.
   - Barge-in ≤ 400 ms with 0 stale audio; 0 false barge-ins; WER ≤ 10%.
   - Then, if attached, the RGB LED and TM1637 display (`ME4_DEVICE_BACKEND=pi`, account in the `gpio` group).
8. **Agent workflows on the Pi** (ACCEPTANCE step 4).
   - The combined documents-and-web route.
   - An official GitHub MCP read.
   - A SIGKILL mid-task resume.
   - Approve one plan and reject another, on the owner's named test repository only.
9. **Official class benchmark**, only after the owner authorizes it. It needs about $1.4–1.9 of system inference, the class judge key (judges about $1.90), and a 1.2 GB `crb fetch` on the Pi. First run the $0 smoke: `crb check --smoke --no-judge` and `crb run --smoke --no-judge` must give 30/30 with proxy cost equal to the adapter ledger. Then run `crb check && crb run` (`--official`, never `--full`). Exact commands and gates: [BENCHMARK.md](BENCHMARK.md#pi-setup-preflight-and-smoke-for-the-next-pi-session-not-run).
10. **Grading artifacts and the release record.**
    - Add a "Pi (this run)" table to STATUS and append the rows, labelled `pi` or `official_benchmark`, to `evidence/results.json` and `.csv`.
    - Update README's "Known limitations".
    - If a fix was needed, tag a successor (`me4-capability-rc-<12-char rev>`), build it reproducibly, record its SHA-256, and stage it through gate 2; the owner installs it.

**Accepted** when gates 1–8 pass, or each miss in 5–7 is recorded with its measured cause. Gate 9 is required for the class score.

## Optional, when the accounts or hardware exist

| Item | How | Budget |
| --- | --- | --- |
| GitHub Pages publication live | Add **Pages: read and write** to the fine-grained token, then rerun one site publish on a disposable repository. This is the only GitHub step not verified live (HTTP 403 on 2026-11-29). | ≈ $0.005 |
| A merged pull request, and a voice-originated GitHub task | One typed "open a pull request … and merge it"; one spoken request, which must wait for approval | ≈ $0.01 |
| Live web research on the Pi | ACCEPTANCE step 4; one first-party question | a few Tavily credits |
| Spotify | `python3 …/src/me4_voice/spotify_auth.py`, then "Play Clair de Lune by Debussy" (needs Premium) | $0 |
| Home Assistant | `deploy/pi/mcp-services.example.json` → `~/.config/me4-voice/mcp-services.json`, plus a long-lived token | $0 |
| Selective visual captions | the appendix below; only for documents approved for cloud processing | up to the per-ZIP budget |
| Raspberry Pi 4 | a full ACCEPTANCE run on that board before calling it supported | as for gates 1–8 |
| Smart Turn endpointing | deferred until labelled Pi pause data exists (DECISIONS) | — |
| Boot start | only if the owner wants it: `setup.py boot on`, reboot, Swift ready without a login; `boot off` undoes it | $0 |
| Licence | the owner's choice; see LICENSING.md | — |

## GitHub authority and its known limits

- **Reads:** any public repository, and private repositories the token can see (verified live), through the official MCP server. 4–10 of 22 allowlisted read tools are offered per question.
- **Writes:** one task plans up to 10 operations from 15 kinds. Writes go to the connected account's own repositories, except issues, comments, pull requests and forks, which may target any named repository. Writing commits to another account's repository as a collaborator is deliberately not allowed, and the token has no such repositories to test.
- **Authorization:** a typed instruction from a signed-in dashboard authorizes its own ordinary steps. Spoken requests, requests to an unauthenticated dashboard, and every deletion wait for one approval. Site publishing is authorized only when the user's words ask to publish.
- **Context:** follow-ups ("rename it", "that page") reach the repositories this conversation's tasks produced, including a build that stopped after its push.
- **Observed model behaviour:** on an ambiguous follow-up the agent may start an extra task. The deterministic scope check refuses anything the user's words don't name, and nothing changes.

## Results by kind of evidence

| Kind | Examples | Where |
| --- | --- | --- |
| Verified on the Pi (`pi`) | Live batch 1 (1.2.0, ten spoken commands: [evidence/pi-live-batch1.json](evidence/pi-live-batch1.json)); Baseline 2: boot 8 s, memory, SIGKILL resume, rollback 1.1 s, unfamiliar 7-file ZIP, push-to-talk 4.32 s; room barge-in 0.5–0.7 s (`c0ffee8`) | STATUS, evidence/results.json |
| Pi recordings replayed (`pi_replay`) | ERLE 36.8 / 34.8 dB; 0 false interruptions | STATUS |
| Live on the laptop (`live`) | Rounds 3–5 acceptance; router A/B; GitHub lifecycle on a disposable repository | BENCHMARK, evidence/live-github-qualification.json |
| Offline, doubles or official binary (`offline`) | the suites; Home Assistant and Spotify doubles; MCP tool-schema sizes; `setup.py init` sandbox | tests/, evidence/mcp-tool-selection.json |
| Projected, not measured | Pi ingest time for class packs (HR about 23 min, CS about 32 min); official-run cost | BENCHMARK |
| Blocked by permissions | GitHub Pages (token lacks `pages=write`) | evidence/live-github-qualification.json |
| Deferred to hardware | every gate above for this release; physical voice; GPIO; Pi 4; the lifecycle states and their resource use on the Pi | this file |

## Appendix: selective visual captions (optional, off by default)

Cloud captioning sends selected original images (full-page rasters, sparse vector figures, picture slides and photos) to OpenRouter's Gemini 3.1 Flash Lite, with zero data retention, data collection denied and a price cap. Enable it only for documents approved for cloud processing.

1. Add to `~/.config/me4-voice/pi-lan.env`; `setup.py` keeps existing settings across installs:
   ```
   ME4_VISUAL_ANSWERS=1                  # answer visual questions from the original pixels
   ME4_VISUAL_CAPTION_BUDGET_USD=0.10    # per-ZIP caption ceiling; unset or below 0.005 disables captions
   ```
2. Run `setup.py restart`. The upload panel then offers "Make diagrams searchable with cloud vision … up to $0.10 per ZIP".
3. Tick the box per upload. Without the tick, or without the budget, ingestion is purely Pi-native.
4. Captions are cached by model, prompt recipe, content digest and locator, so a re-upload makes zero caption calls. The upload record shows `visual.state`, `provider_calls`, `billed_usd` and `uncertain_requests`.

Laptop cost reference: 8 images cost $0.0052; a two-page ZIP cost $0.0014.
