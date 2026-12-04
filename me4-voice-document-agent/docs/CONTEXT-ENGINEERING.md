# Swift ME4: system, prompt and context engineering

Initial audit snapshot: source `90807d0` (2026-12-04, WSL). The frozen 1.3.21 release addendum below is authoritative for current model routing and prompt changes. [ARCHITECTURE.md](ARCHITECTURE.md) has the component diagram, and [PROMPT-REGISTRY.md](PROMPT-REGISTRY.md) indexes prompt symbols, historical full-text snapshots and current release fingerprints.

Evidence labels used here:

- **Configured**: a value read from source or the deployment profile.
- **Observed**: taken from saved traces, mostly at earlier revisions.
- **Absent**: no such control was found in the paths reviewed.
- **Unmeasured**: the control exists, but no comparison supports its value.

This review made no provider calls and did not contact the Pi. The only network reads were OpenRouter's public, unauthenticated model catalog.

## Frozen 1.3.21 release addendum (2026-12-05)

Verified against release code `2e6b1df226e41bca76932cb05d09fe23dccaaa96`. The earlier audit tables below remain useful for the measurements explicitly dated there; they must not be read as a full re-audit of every post-`90807d0` code change.

| Role | Current release setting | Boundary and fallback |
| --- | --- | --- |
| Structured routing | `google/gemini-3.1-flash-lite`, routed through OpenRouter with Google AI Studio and Google Vertex as allowed Google providers | Bounded request deadlines; only a timeout receives one fresh attempt. Router failures can fall back to local route rules. |
| Default text answer | `z-ai/glm-5.3-flash`, restricted to `wafer/us` | No general provider cascade. One mixed document/web answer path may use a single 12-second Gemini request after the first GLM attempt times out; HTTP errors, refusals, malformed answers and non-timeout failures do not trigger this fallback. |
| Vision, planning and other structured calls | `google/gemini-3.1-flash-lite` | Uses the bounded Google provider policy; original pixels leave the Pi only for an enabled visual request. |
| Speech | Deepgram `nova-3` ASR and `aura-2-thalia-en` TTS | Audio is sent only after local wake/session or push-to-talk activation. |
| Search | Tavily | Public query clause only; selected page content is then quote-checked against its original URL and dated evidence. |
| Retrieval | SQLite FTS5 plus FastEmbed BGE-small on ONNX Runtime; selective Tesseract OCR | Retrieval and embeddings are local to the Pi. |
| Wake and voice activity | Sherpa-ONNX keyword spotting, Silero VAD, PipeWire echo cancellation and Pipecat | Local processing before speech session opens; current release's physical voice metrics remain unmeasured. |
| GitHub reads and writes | Official GitHub MCP read tools and scoped GitHub REST/data operations for writes | Destination/ref/path are resolved before mutation. The resulting artifact is read back; model text alone is never a success receipt. |

The release uses one cumulative task/turn context. Interactive turns retain up to the configured recent-turn window; task and document tools receive the resolved question plus current verified evidence rather than raw conversation history. Prompt text is versioned by the Git commit; Swift does not attach a prompt-version ID to each runtime trace. [PROMPT-REGISTRY.md](PROMPT-REGISTRY.md) records the changed 1.3.21 prompt fingerprints and source symbols.

The installed acceptance, provider spend, source freshness limitations and exact measured latencies are summarized in [EVALUATION.md](EVALUATION.md) and [STATUS.md](STATUS.md). They are separate from the historical token and latency distributions below.

## 1. Execution boundaries and components

| Component | Runs on | Responsibility | Tool stack | What leaves the Pi |
| --- | --- | --- | --- | --- |
| Dashboard, auth, uploads | Pi (`me4-pi-lan`) | HTTPS and WebSocket, token, ZIP intake | aiohttp | Nothing |
| Voice runtime | Pi | Wake word, voice activity, echo cancel, interruption | Pipecat 1.15, sherpa-onnx, Silero, PipeWire | Nothing before a session opens |
| Speech | Pi MCP servers, cloud models | Streaming recognition and synthesis | MCP 2.3 over stdio; Deepgram `nova-3`, `aura-2-thalia-en` | Session audio; reply text |
| Index and retrieval | Pi | Parsing, OCR, FTS5, embeddings, ranking | SQLite FTS5, PyMuPDF, python-pptx, Tesseract, FastEmbed with BGE-small on ONNX Runtime 1.32 | Nothing |
| Exact tables | Pi | Query execution and arithmetic | SQLite; a cloud call writes the query plan | Table names, columns, examples, row labels |
| Router and answers | Pi code, cloud models | Route choice, quote selection, written answers, verification | OpenRouter | Question, recent turns, matched file names and words, selected passages |
| Visual answers (opt-in) | Cloud | Read original image pixels | OpenRouter (Gemini) | Up to 2 page images |
| Web research | Pi code, cloud search | Search, quote verification, dating | Tavily; OpenRouter | Public query clause; retrieved pages go to the selector |
| Agent | Pi | Multi-step tool loop and guards | LangChain 1.4 `create_agent`, LangGraph 1.2 | Messages, tool schemas, tool results |
| Durable tasks | Pi (`me4-pi-lan-jobs`) | Research, site and GitHub jobs, approvals | SQLite queue, LangGraph checkpoints, Chromium | Generation payloads; GitHub writes |
| Devices and services | Pi | Light, timers, music, weather, optional MCP | GPIO, Spotify, Open-Meteo, MCP | Per device or service |

Data flow for one turn: input → deterministic fast paths → structured router call → one single-purpose pipeline or the agent → verification → conversation record → text and speech. Writes outside the Pi go through the jobs queue.

## 2. Models, routes and fallback

| Call | Model and provider policy | Reasoning | Output cap | Total deadline per attempt |
| --- | --- | --- | --- | --- |
| Router (`swift_route`) | Gemini 3.1 Flash Lite; AI Studio, then Vertex | minimal | 2,048 | 6 s, then 8 s |
| Extractive document quotes | Gemini, same policy | low | 1,024 | 20 s, then 25 s |
| Web quote selection | Gemini | minimal | 1,024 | 20 s, then 25 s |
| Written in-depth document answers (`cited`) | GLM 5.3 Flash, `wafer/us` only, no fallback | low | 4,000 | **120 s**, no repeat on timeout; one extra try if the reply is empty or cut off |
| Comparisons and web synthesis (`grounded`) | GLM (Gemini when images are attached) | low; minimal for web | 1,200 | by output cap |
| Semantic verification | GLM | low | 1,500 | 15 s for the sentence judge |
| Table query plan | Gemini | low | 1,024 | 20 s, then 25 s |
| Agent step | Gemini | low | 2,048 | 20 s, then 30 s |
| Report, report review | Gemini | low | 6,000 / 3,000 | 120 s |
| Site generation / GitHub plan | Gemini | low | 16,000 / 8,000 | 120 s |
| Retrieval translation (non-English mismatch) | Gemini | minimal | 300 | 8 s, no repeat |
| Visual answer / page caption | Gemini | low | 1,024 / 650 | 20+25 s / 20 s |

**Fallback policy**

- Gemini may move between two Google hosts. GLM is pinned to one host. A GLM outage fails written answers, and `ME4_ANSWER_MODEL=gemini` is a manual restart-level switch. This audit snapshot predates the restricted mixed-answer timeout fallback documented in the 1.3.21 addendum.
- Only timeouts are retried, once. Refusals, HTTP errors and malformed replies are not. A stream that has delivered text is never repeated.
- A router that times out twice, or returns an unusable reply, falls back to local rules: strong document matches take the cited document path, otherwise Swift asks or reports that the model is slow.
- Failed `data` and `documents` routes escalate to the agent for listed reasons (`agent.ESCALATE`).

**Rationale on record** ([DECISIONS.md](DECISIONS.md), source comments)

| Choice | Evidence | Limit of that evidence |
| --- | --- | --- |
| GLM for text answers | Fixed evidence: 11/12 vs 4/12 strict, 36/36 vs 29/36 released facts, about 10% of cost | Small panel |
| Minimal router reasoning | 16 cases × 2: 32/32 vs 31/32; p50 about 1.0 vs 1.3 s | Router only; later prompt growth not re-run |
| Agent only for composite requests | Composite 3/8 router, 7/8 loop, 8/8 hybrid | Small panel |
| Low reasoning elsewhere | none; "not re-qualified" in source | **Insufficiently justified** |

**Qualified profile** (`deploy/pi/qualification.env`): `ME4_ANSWER_MODEL=glm`, `ME4_SEMANTIC_VERIFY=1`, `ME4_EVIDENCE_REASONING=1`, `ME4_STRUCTURED_CRAG=0`, `ME4_WEB_RECOVERY=1`. The last two are read only by the benchmark adapter (`bench_adapter.py`). They do not change the Swift assistant's web route. Existing overrides on an installed Pi win during upgrade, so the effective values must be read on the device.

## 3. Prompts

Prompts are constants beside the code that verifies their output. Versioning is by Git; no prompt has a version identifier and traces do not record one. The registry adds content hashes.

| Layer | Prompts | Enforced by code afterwards |
| --- | --- | --- |
| System policy | `agent.ROUTE_PROMPT` (7,076 characters), `agent_loop.PROMPT` (agent) | Strict route schema, clause selection, action-claim filter |
| Task | quotes, grounded, cited, calculation, visual, table plan, web selection, report, site, GitHub plan | Verbatim quote match, figure support, source digest, date window |
| Verification | `semantic.PROMPT`, `semantic.SCOPE_PROMPT`, `report.REVIEW`, `site_evidence` | A model verdict only releases or blocks; deterministic checks run first |
| Correction | one retry with the rejection reason (grounded, web selection, agent figures) | Bounded to one |

Untrusted content is declared as data in prompts. The stronger controls are structural: the router chooses among user-derived public clauses, the agent's web queries pass a private-identifier check, figures must come from the question or a tool, and receipts replace model claims about actions.

**Assessment.** `ROUTE_PROMPT` has grown by appending incident-driven rules. It is sent on every routed turn, and no cached prompt tokens appear in the 44 saved router records. No ablation shows which clauses are still needed.

## 4. Context capacity, limits and consumption

| Model | Provider capacity (public catalog, 2026-12-04) | Largest configured output | Configured input limit |
| --- | --- | --- | --- |
| Gemini 3.1 Flash Lite (both hosts) | 1,048,576 context; 65,536 output | 16,000 | **Absent**: no token estimate before dispatch |
| GLM 5.3 Flash on `wafer/us` | 1,048,576 context; 943,718 output | 4,000 | **Absent** |

Input size is bounded only indirectly, by character and count limits:

| Input | Configured bound |
| --- | --- |
| User question | 2,000 characters |
| History sent to router and agent | last 3 turns; user text 2,000 characters, answer **200** characters |
| Router document probe | 3 files, up to 8 matched words each; no passage text |
| Retrieved passages | 6, or 8 for in-depth questions; prose cut to 6,000 characters, table row groups to 3,000 |
| Web selector evidence | 5 results, 12,000 characters each (up to 60,000), per search |
| Agent tool results | GitHub read 6,000 characters; service MCP 4,000; no overall bound |

### Observed token use

| Sample | n | p50 | p95 | max |
| --- | ---: | ---: | ---: | ---: |
| Router input tokens (16 saved result files) | 44 | 1,647 | 1,952 | 2,175 |
| Router output / reasoning tokens | 44 | 121 / 0 | 161 / 123 | 275 / 233 |
| Agent model calls per turn | 8 turns | 3 | 4 | 4 |
| Agent input tokens per call | 21 | 1,539 | 4,281 | 4,425 |
| Agent input tokens per turn | 8 | 4,689 | 16,680 | 16,680 |
| Gemini extractive quote input (ledger `grounded_quotes`) | 14 | 553 | 729 | 7,117 |
| GLM `grounded_answer` input (mostly benchmark runs) | 207 | 3,822 | 4,722 | 139,932 |

Observed product use is far below capacity and below the agent's 80,000-token budget. The samples are small, mix revisions and cannot bound large-document or long-page web turns. The one saved web packet measured here was 52,756 characters.

### Observed latency

Ledger figures cover settled calls only, so failed and abandoned calls are missing.

| Measure | n | p50 | p95 | max | Source |
| --- | ---: | ---: | ---: | ---: | --- |
| Router call, saved runs | 318 | 1.1 s | p99 2.1 s | 3.7 s | [STATUS.md](STATUS.md); one further 31.98 s call led to the total deadline |
| Router stage, result records | 44 | 1.31 s | 2.11 s | 3.46 s | scratch result files |
| Agent step, 2026-12-04 integrated runs | 43 | 2.04 s | 3.85 s | 4.34 s | ledgers; 1 of 43 ended at the length limit |
| Agent loop | 7 | 8.4 s | 10.1 s | 10.1 s | result records |
| GLM written text (mostly benchmark) | 1,188 | 2.6 s | 7.4 s | 46.9 s | ledgers |
| GLM sentence entailment | 119 | 1.7 s | 4.4 s | 11.0 s | ledgers; includes 1 length stop at 1,500 |
| Site generation | 7 | 3.2 s | 3.7 s | 3.7 s | ledgers |

Physical Pi first audio, 53 turns on an earlier release ([READINESS.md](READINESS.md)): direct 1.9–2.9 s, documents 3.4–5.3 s, web 7.3–20.7 s; agent loop 2.6–16.9 s. The targets (2.5 s direct, 4.5 s cited) were not met. **The consolidated candidate has no physical latency measurement.**

## 5. Conversation history

| Property | Behavior |
| --- | --- |
| Retention | 12 turns per conversation, 24 h, 500 conversations |
| Sent to models | 3 turns, truncated as above. Dedicated answerers get a resolved question and current evidence instead |
| Summarization or compaction | **Absent**. Truncation is by character prefix |
| Persistence | SQLite in the jobs database when configured, otherwise process memory |
| Interruption | The question is kept, the unheard reply is dropped |
| Reset | A new conversation ID, or the dashboard's clear request |
| Evidence | Not carried in history. Follow-ups retrieve again, or re-anchor on a verbatim prior quote |

The 200-character answer cut keeps stale facts from being repeated uncited. It can also drop the entity a follow-up refers to when that entity appears late in an answer. **Unmeasured.**

## 6. Retrieval and evidence selection

| Stage | Configured behavior |
| --- | --- |
| Passage unit | PDF page; slide or notes; text or Markdown block; DOCX section; 25-row table group. No overlap, and no length-based split of PDF pages |
| Embedding input | 512 tokens; the rest of a long passage is not represented in its vector |
| Lexical search | FTS5 bm25 over the full passage |
| Hybrid | top 100 from each ranking, min-max normalized, equal weights ("untuned" in source), then heading fusion |
| Final candidates | 6, or 8 in depth; up to 2 images |
| Excerpt to the model | first 6,000 characters of prose, 3,000 of table row groups (`index.excerpt`), whitespace collapsed; 3,000 for all until 2026-12-04 |
| While vectors are incomplete | half the slots reserved for lexical hits |
| Verification | verbatim quote in the excerpt, figures supported, source digest still current |
| Web | 5 results per search; at most 4 searches, 5 selections, 5 credits; 25 s checked between attempts |
| Evidence budget in tokens | none per se; at most 8 × 6,000 characters, reported with each turn (section 11) |

## 7. Agent execution

| Control | Value | Note |
| --- | --- | --- |
| Model calls / tool calls | 8 / 12 | LangChain limit middleware |
| Wall clock | 90 s | Checked before a model or tool step; a running step finishes |
| Tokens | 80,000 | Counts agent-model calls only, not calls made inside tools |
| Parallelism | tools serial; document searches in one step prefetched, 4 at most | Visual questions stay serial |
| Repeats | answered search reused within a turn; the same refusal twice ends the turn | Repeated *web* queries are not deduplicated |
| One task per turn | second site or GitHub task refused or returned | |
| Tool exposure | 8 built-in tools, withheld when the backend is absent; GitHub reads chosen by request; matching MCP services | [Prompt registry and schemas](PROMPT-REGISTRY.md) |
| Tool-result retention | full results stay in the message list until the turn ends; next turn sees only the 200-character answer | No in-turn compaction |
| Final check | unsupported figures get one correction, then abstention | |

## 8. Durable tasks, deadlines and interruption

| Property | Behavior |
| --- | --- |
| Task memory | `jobs` and `job_steps` rows; LangGraph checkpoints; step output stored with cleared intent |
| Crash during a provider call | `interrupted`; repeated only on explicit retry; finished steps reused |
| External writes | in-flight marker first; a retry reads GitHub before writing |
| Approvals | bound to a plan digest |
| Site tests | one bounded repair, judged by the original checks |
| Cancellation | at step boundaries; an in-flight call is not cut off |
| Worker health | heartbeat 5 s, stale after 90 s |
| Whole-job deadline | **Absent**; bounded per call |
| Whole-turn deadline | 60 s for `agent.turn` (`ME4_TURN_DEADLINE_S`, 0 disables): every OpenRouter attempt and Tavily search gets at most the remaining time and nothing is sent once spent. Local work is not interrupted. Background jobs set none |
| Barge-in | stops speech and fences stale audio; stops further agent steps; does not abort an in-flight request, which may be billed |
| Tavily timeout | 20 s total per search, less when the turn has less left |
| Spend | per-turn and daily totals recorded (60 days); no runtime spending cap found in the assistant turn path |

## 9. Web verification history and current release follow-up

State from the consolidated review: discovery found publisher pages for both test questions, and neither produced a verified live answer on this candidate. An offline replay of the saved packets (`scratch/final-integration-20261204/checks/packets.jsonl`, no provider calls) shows:

| Case | Finding |
| --- | --- |
| Cygnus XL capture, past week | The canonical capture story (W5, 1,569 characters) has no provider publication date and no date in its text. Its URL contains `/2026/12/01/`, which `research.dated` does not read. With a 7-day window, W5 fails `in_window` and **never reaches the selector**. `citation_dates` also returns nothing for its correct capture quote. Other pages in the packet remain eligible but are not the capture story |
| Latest stable Python | All five sources are undated. The packet is 52,756 characters, including three pages cut at 12,000. One source excerpt names 3.15.1 and another 3.15.2. The selection never ran: the request exceeded the remaining test reservation |

So freshness behavior is verified on fixed short excerpts (4/4, [STATUS.md](STATUS.md)) and with provider doubles, not on live discovery. The packet size problem was a limit of that test run, not of the product, which has no input limit. Cutting pages naively is unsafe: query windows and prefix clipping each lost late-page answer spans in the [earlier screen](PROMPT-CONTEXT-COMPARISON.md).

**Update after `ea50de3`.** The findings above were addressed in `research.py`; [STATUS.md](STATUS.md) has the offline and live results and their limits. Current behavior:

- A page with no publisher or header date takes the date in its article address (`date_basis: url`). It is never reported as a publication or event date, and a windowed answer without an event date says which page date places it.
- Selector packets over 20,000 characters keep short pages whole and, for long pages, the opening and best-matching original passages. An abstention is repeated on the full pages.
- A "latest release/version of X" question searches X's own domain first when a model proposal's base name equals X. A quoted release older than a dated entry on the publisher's pages is re-asked once, then declined. A third-party answer says it was not confirmed on the publisher's pages. Background research jobs do not perform the domain search or add that note.

## 10. Implemented follow-ups and remaining fine-tuning candidates

All three items below were implemented in prior candidate work. The installed 1.3.21 evidence and remaining limitations are in the release addendum and [STATUS.md](STATUS.md); these historical proposals are not instructions to repeat the experiments.

### A. Date eligibility for canonical publisher pages (web freshness)

- **Evidence:** section 9; reproducible offline.
- **Change to test:** accept an unambiguous `/YYYY/MM/DD/` publisher URL date as a lower-priority page date, labeled with its basis. A publication date must still not become an event date.
- **Pass:** W5 becomes eligible; old-event recaps and superseded-release controls still abstain; then one bounded live run of both cases returns the publisher-checked answers.
- **Risk:** URL dates can be archive or update paths. Event-window verification of "2:54 a.m." still needs a date tied to the quote, so eligibility alone may not be enough.

### B. Query-relevant text beyond the 3,000-character excerpt (document answers)

- **Evidence:** share of passages in saved indexes longer than the excerpt, whitespace collapsed:

| Index (scratch) | PDF pages over 3,000 | PDF characters beyond |
| --- | ---: | ---: |
| Astronomy (`embed-waste/astro-base.sqlite`) | 512 / 1,149 (45%) | 8.6% |
| Corvane (`corvane/replay138/corvane138.sqlite`) | 169 / 778 (22%) | 7.4% |
| Medium demo (`overnight-20261204/laptop-idx/medium.sqlite`) | 22 / 576 (4%) | 1.7% |

  FTS5 can rank a page on words the model never receives. CSV groups are cut far more (68–84% of characters), but exact table questions use the stored rows instead.
- **Change to test:** for an over-long passage, send the head plus the best query window within a fixed per-passage budget, as contiguous original text with the same locator.
- **Pass:** held-out questions whose answers lie past character 3,000 become answerable, with no regression on the saved panel and a measured token and latency change.
- **Not established:** how many real questions fail because of this. Screen that first and drop the item if none do.

### C. A whole-turn deadline

- **Evidence:** physical web first audio of 7.3–20.7 s and agent loops to 16.9 s; written answers allow 120 s; agent and research budgets are checked only between steps; Tavily has no total deadline.
- **Change to test:** pass one remaining-time value to each provider call (including Tavily), cap voice-turn written answers well below 120 s, and say plainly when time ran out. Background jobs keep their long limits.
- **Pass:** with a local slow-drip mock, every voice turn ends within the chosen bound; saved successful turns are unaffected.
- **Not established:** the right bound. Observed GLM p95 is 7.4 s with a 46.9 s maximum on a mostly benchmark workload.

### Before architecture freeze

The architecture can be frozen with these as known limits. A is the open acceptance gate for live web claims. Also unmeasured and worth recording in traces: prompt hash, input tokens per call by route, truncation events and the effective profile.

## 11. Context budgets and observability

Each typed or spoken turn now returns `context`: model calls, provider input tokens in total and for the largest call, request bytes, per-call name and tokens, and `over_budget`. The dashboard turn record carries it. Failed calls are not counted.

| Workload | Time | Input budget | Enforced? |
| --- | --- | --- | --- |
| Interactive turn | 60 s | 24,000 tokens per call, 60,000 per turn | Time yes; tokens reported only |
| Background task | per-call limits (up to 120 s) | none set | No turn deadline |

The token budgets sit well above observed use (router 2,175; agent turn 16,680; the largest 6,000-character document call 7,912). Nothing shows what should be dropped when one is exceeded, so nothing is.

Reviewed and left unchanged: history (3 turns, answers at 200 characters) is not excessive; a saved router request is 7,076 characters of policy, 1,253 of schema and 562 of turn data (1,617 tokens), so the policy prompt dominates, but no clause was removed without a router ablation; clause 1 repeats the question, and removing it caused a mixed-route regression [earlier](PROMPT-CONTEXT-COMPARISON.md). Two routing calls are now skipped: identity questions and personal-website requests when a profile is configured.

## 12. Owner profile (personalization)

| Property | Behavior |
| --- | --- |
| File | `~/ai231/me4-voice-document-agent/var/config/profile.json`, or `ME4_PROFILE`. Owner-only mode (600), not a symlink. [Example](PROFILE.example.json) |
| Fields read | `display_name` (required), `current_role`, `background`, `preferences`, `site_preferences`. Anything else is ignored |
| Separate from memory | Not in conversation turns or task memory until used; read at each use |
| Identity questions | Answered locally, no model call; the answer is withheld from later model context |
| Personal website | "Create my personal website", "build me a portfolio" and similar queue the build with the configured facts and no routing or clarification. Other sites do not receive the profile |
| Leaves the Pi | Only in a personal-website build: the facts go into the task goal (jobs database) and the generation request. Publishing follows the existing rule: a typed signed-in request to publish authorizes it, a spoken one waits for approval |

This is configuration, not speaker authentication: anyone who can talk to Swift can ask who its owner is. ME3's profile had the name and current role and searched public sources for more; ME4 uses only what the owner configured. General answers are not personalized by preferences.

## 13. Reasoning effort and numerical release

Eight synthetic multi-step questions (arithmetic, cross-document conflict, synthesis), two draws each, same GLM route, evidence and prompts:

| Arm | Raw answer correct | Released correct (with needed citations) | Generation reasoning tokens, total | p50 turn |
| --- | --- | --- | ---: | ---: |
| Low | 16/16 | 3/16 (3) | 783 | 3.0 s |
| Medium | 16/16 | 5/16 (4) | 1,046 | 3.0 s |

Raw correctness is a pattern check on the reply. The setting is sent and billed reasoning varies, but not in order: on one hard prompt low, medium, high used 1,454 / 188 / 190 tokens, then 168 / 126 / 358, and only two of those six answers were right (one low, one high). **Medium is not adopted**: there was no reasoning shortfall on the document cases, and the provider's response to the setting is not dependable.

The shortfall is release. Correct derived figures are refused when the model writes arithmetic in a form the checker cannot execute. Two repairs were tried and **rejected**: a checker-fed rewrite (4/16 to 6/16 released, median 2.5 to 4.4 s) and adding the calculation instructions to more questions (2/16 released). A structured calculation plan in the generator's output is the untested next step. These are synthetic cases chosen to need arithmetic, not a release rate for ordinary questions.

## 14. Structured calculations

Since `bdf396a`, a written document answer whose question needs arithmetic (`structured_calc.QUESTION`, with evidence reasoning on) uses one JSON reply: operands, steps and sentences. `ME4_STRUCTURED_CALC=0` restores the prose path. Other questions and the benchmark adapter are unchanged.

| Check | Rule |
| --- | --- |
| Operand | written in the one unit it cites; a percentage must be written as one there |
| Step | one of 15 allowlisted operations executed with Decimal; the model's result must reproduce within rounding (0.5%). A failed step cannot be printed or built on |
| Pairing | a raw part and whole (percent, ratio), or value and weight, come from the same unit; sums and differences need matching units of measure |
| Sentence | computed figures are placeholders; the existing per-sentence checks (figures, bounds, series, causal, trend, attribution) are unchanged, and every released sentence goes to the existing scope review. If the first sentence fails, nothing is released |

The reply is requested as text and parsed. With the provider's schema-constrained output, string fields came back corrupted in 5 of 7 replies. There is still one generation call and one review call. [STATUS.md](STATUS.md) has the measurements. Limits: operand choice (entity, period, actual or target) rests on the scope review, which is a model; a part and whole stated in different units are refused even when legitimate; trend words need "from A to B" in the sentence; date arithmetic is not covered.

## 15. Spreadsheet and Word documents

| Format | Read | Exact queries | Not read |
| --- | --- | --- | --- |
| XLSX | cell values, shared strings, dates, bounded formulas, native charts (title, series, categories, values); first 20 visible sheets, 200 columns, 50,000 rows | SQLite table engine, one table per query | images, macros, pivot caches, defined names, external links |
| CSV | rows; scalar aggregates over larger files by streaming | same | |
| DOCX | headings, paragraphs, tables (header repeated in every 25-row group), image alt text | none: table figures reach answers as retrieved text | native charts, footnotes, headers and footers |
| ZIP | the supported formats; hidden files, `__MACOSX`, `~$` lock files, `Thumbs.db`, `desktop.ini` skipped | | nested archives |

The table engine is SQLite; there is no DuckDB in this project.

### Formula values

| State | Meaning | Shown as |
| --- | --- | --- |
| raw | a typed cell | the value |
| cached | the file's saved result, reproduced by Swift or from a formula Swift cannot compute | "saved formula result" |
| computed | no usable saved result; computed by `xlsx_formula` | "computed by Swift" |
| unavailable | unsupported, circular, over budget, an error, a blank or text used in arithmetic, or a saved result that disagrees with Swift's | "unavailable"; a query that needs it abstains and names the rows |

A zero saved by a writer that set `fullCalcOnLoad` is treated as no result. The bounded evaluator supports `+ - * / ^ & %` and comparisons; SUM, AVERAGE, MIN, MAX, COUNT, COUNTA, ABS, ROUND, ROUNDUP, ROUNDDOWN, IF, IFERROR, AND, OR, NOT, SUMIF(S), COUNTIF(S), AVERAGEIF(S), MINIFS, MAXIFS, SUMPRODUCT, exact VLOOKUP, XLOOKUP, MATCH and INDEX, DATE, ISO DATEVALUE, numeric VALUE, limited numeric/date TEXT formats, YEAR, MONTH, DAY, and ascending/descending RANK/RANK.EQ. TODAY/NOW require the explicit evaluation timestamp supplied while parsing the workbook; volatile saved caches are recalculated against that timestamp. Same-workbook sheet references, ranges, whole columns and shared formulas are supported.

Wildcards, array and data-table formulas, names, structured references, external references, macros, unsupported text formats/locales and unlisted functions remain unavailable. The evaluator is a bounded parser, not a formula execution engine: no code is executed; limits are 4,000,000 evaluation steps per workbook, 60,000 cells per range, 60 nested cell references and 2,000 characters per formula. Known spreadsheet errors propagate and IFERROR handles them; missing, unsupported or inconsistent values remain unavailable rather than becoming zero or blank. Supported saved results must agree with Swift's result; otherwise the formula is unavailable. A stale saved cache for a formula Swift cannot compute cannot be detected. If a sheet is cut at an import limit, no formula result is offered for the truncated workbook.

**Independent check (synthetic workbook, WSL, 2026-12-04).** The implementation was compared with separately hand-calculated expected results for arithmetic and power association; conditional aggregations; exact lookups; cross-sheet references; leap-day and date-serial arithmetic; ISO date, numeric and restricted text conversion; ranks in both orders; volatile TODAY/NOW at a fixed evaluation timestamp; and error propagation/IFERROR. See the dated [STATUS.md](STATUS.md) record. This qualifies the listed cases only. It does not establish compatibility with Excel or LibreOffice across their full function sets, locales, or file edge cases.

## 16. Current limit semantics at the freeze candidate

The preceding tables distinguish three different mechanisms that should not be called interchangeable "token limits":

| Control | Current behavior | Enforcement |
| --- | --- | --- |
| Provider `max_tokens` | Per-request output cap set by each route; provider may stop earlier. Some models count reasoning against the same cap. | Sent with the request |
| Agent loop, 80,000 tokens | Counts provider-reported total tokens across agent model calls; checked before a subsequent model call. Also limited to 8 model rounds, 12 tools and 90 seconds. | Application guard; not a provider input-window limit |
| Interactive turn, 60 seconds | `ME4_TURN_DEADLINE_S` (default 60; 0 disables) bounds OpenRouter and Tavily requests by remaining turn time. Background tasks do not inherit it. | Deadline enforced on those provider requests |
| OpenRouter input thresholds, 24,000 per call / 60,000 per turn | Compared with reported input-token usage and exposed in the turn's context report. No input is removed or rejected when exceeded. | Advisory telemetry only |
| Evidence/context report | Reports provider-reported input token totals, largest call, request bytes and per-call records for successful measured calls. | Observational; failed calls are absent |

Thus model context capacity is not an application limit, character counts are not token counts, the 24k/60k thresholds are advisory, and the 80k agent budget is a separate application guard. There is no general pre-dispatch tokenizer that predicts input tokens or trims context to the advisory thresholds. These values are implementation settings, not qualified safe maxima for every provider or workload.

## Reproducing the figures

Token and latency tables were aggregated from `settle` records in `spend*.jsonl` ledgers and from `routing_usage` and agent `usage` records under the ignored `scratch/` directory, deduplicated by identical values. Raw traces are local and not in Git, so an outside reader can check configured values from source but not the observed distributions. Excerpt shares count `evidence` rows in the named SQLite indexes.
