# Swift: A Full-Duplex Multimodal Document Agent — Evaluation

| Field | Value |
| --- | --- |
| Evaluation record | 2026-12-05 (Asia/Singapore) |
| Historical benchmark release | Swift 1.3.21, code commit `2e6b1df226e41bca76932cb05d09fe23dccaaa96`, tag `me4-capability-rc-2e6b1df226e4` |
| Historical release metadata commit | `a26a5bf282381ce1d2e4710f2b5d58c84d4de5c6` |
| Installed runtime | Swift 1.3.23, Raspberry Pi 5, aarch64, Python 3.13.5 |
| Audience | Project review and academic demonstration |

## Executive summary

Swift 1.3.23 passed representative installed checks for HTTPS, corpus analytics, artifact delivery, and GitHub read-back. Historical 1.3.21 and 1.3.22 checks retain their own evidence. See the separate installation, transcript replay, simulated interruption, and physical rehearsal results below.

The frozen Swift 1.3.21 runtime now has a scored WSL benchmark subset. It reproduced all 533 historical top-10 retrieval rankings and scored 21/24 fully correct with gold evidence and 16/24 end to end. The matched baseline scored 20/24 and 13/24, respectively. The full official class-v1 run remains open.

The benchmark used cached public evaluation packs and an isolated copy of the 1.3.21 code. The later installed acceptance did not rerun the benchmark.

## Swift 1.3.23 installed acceptance

The standard updater installed `fb0f15d1e91b` on 2026-12-05. The service preserved active corpus and device settings, credentials, TLS material and manual startup. The signed dashboard returned HTTP 200 and the unsigned dashboard returned 401 on the hotspot IP. The hostname certificate passed against the same IP using explicit address resolution.

| Workflow | Observed evidence |
| --- | --- |
| Weekly public research | Live Tavily responses covered the Nov. 30–Dec. 5 local window. Early attempts exposed topical drift and a retrospective. The final qualification reused those captured search responses, verified original publication evidence, and published two dated technical developments. The production worker and independent GitHub read-back agreed on the bytes, branch and commit. |
| Installed publication and status | A voice-origin replay reused the verified research evidence, reached the real GitHub read-back without a duplicate write, and returned the branch, commit and URL from the durable receipt. The contextual side-branch request was normalized and queued in an isolated check. |
| Installed analytics and citations | Voice-origin transcripts clarified an ambiguous product size and drink category. The corrections produced the independent basket totals and five-row CSV. The combined visual check read the original local curriculum evidence and used a diagram fixture. The speech rendering contained both source labels. |
| Installed exports | Authenticated JSON and single-page PDF delivery passed on synthetic data. The extracted PDF cells matched the expected results. CSV and XLSX have verified historical artifact checks. |
| Installed conversational controls | A simulated barge-in stopped the active phrase and discarded stale audio. Named goodbye passed the session-control parser. The authenticated installed dashboard reported wake readiness. |
| Installed hardware and providers | A red-light request reached the real GPIO pin and the test restored the prior setting. Timers were routed and scheduled. Expiry did not fire in two checks. A forced primary-provider timeout fell back to Google AI Studio in 2.05 s on public test input. |

The physical rehearsal on 1.3.22 observed wake, plain goodbye and reactivation, audible timer expiry, and green LED on/off. The current acceptance used injected transcripts and simulated speech controls. It adds no new room-acoustic measurements and sent no private diagram pixels. The 50-case corpus score, matched benchmark, selected corrections and independent fresh holdout retain their original samples and revisions. [Public research verification](https://github.com/ercallagon/swift-me4-final-live-qualification-20261205/blob/1fc23b9b143ab4b0a55b5a62ad0064c93faf4265/technical-briefs/report.md)

## System and evaluation method

The system is a Raspberry Pi hosted document and voice assistant. The dashboard, voice pipeline, router, tools, document index and durable task worker run on the Pi. SQLite FTS5 and local BGE embeddings support retrieval; OCR and visual evidence are selective. Exact spreadsheet plans are checked and executed locally with Decimal arithmetic. OpenRouter supplies language and vision inference, Deepgram supplies speech recognition and synthesis, Tavily supplies public web search, and the official GitHub MCP server supplies repository reads. Narrow GitHub REST operations publish artifacts and verify them from the resulting remote commit.

See [Architecture](ARCHITECTURE.md), [Context engineering](CONTEXT-ENGINEERING.md), [Prompt registry](PROMPT-REGISTRY.md), and the dated [benchmark log](BENCHMARK.md) for implementation and prior methods. The frozen release profile defaults to `z-ai/glm-5.3-flash` through Wafer US for text answers, with `google/gemini-3.1-flash-lite` through Google AI Studio/Vertex for routing, vision, planning and other model tasks. A single Gemini retry is available after a GLM timeout on the mixed document/web answer path; there is no general model cascade. Speech uses Deepgram `nova-3` and `aura-2-thalia-en`. Local retrieval uses FTS5 and FastEmbed with BGE-small on ONNX Runtime.

Evidence labels in this report mean:

- **Pi acceptance:** release code exercised on the installed Pi through its production interface; physical speech is called out separately.
- **Live laptop:** real external providers or GitHub were used from the laptop.
- **Offline:** local code, deterministic fixtures, saved outputs, or test doubles; no provider was called.
- **Historical benchmark:** a scored sample from the exact revision and protocol named in its row. It is not silently transferred to 1.3.21.
- **Official benchmark:** the class-v1 run and official scoring protocol. It has not been run.

The latest 1.3.21 acceptance was drawn from focused questions and existing release evidence, not a stratified unseen benchmark sample. Aggregate private-corpus evidence is reported without question text, answers, filenames, or source-derived details. No professor-provided content or derived private data is included in this report or in the public GitHub research artifact.

## 1.3.21 installed acceptance

| Capability | Result and measured evidence | Evidence boundary |
| --- | --- | --- |
| Document analytics | Basket comparison passed in 0.06 s; the prerequisite chain passed in 0.04 s; directory lookup passed in 4.32 s; filtered CSV export passed in 2.09 s. Source rows, totals, citations, and requested output columns were checked. | Pi acceptance on the active professor corpus; no private answer details are reproduced here. |
| Fresh public news and follow-up | Five dated deep-learning items in 3.14 s; a short contextual follow-up about robotics returned five items in 9.47 s. | Pi acceptance using public sources. |
| Timestamped stock information | NVIDIA in 3.57 s and AMD follow-up in 4.60 s returned USD quotes, Nasdaq exchange timestamps and open-session status. | Pi acceptance. Provider availability remains an external dependency; the keyless web snapshot fallback is explicitly labeled with freshness limitations. |
| Combined document and web | Correctly joined two facts from a synthetic local document with current official Python-support information in 5.19 s. | Pi acceptance with synthetic local data and public web evidence. The reply added an unnecessary date caveat; this is a presentation limitation. |
| Research and GitHub publication | Public report, requested non-default branch, exact file bytes, commit and five citations were verified remotely. An interrupted create-after-502 path and an already-existing branch were separately checked offline for safe reconciliation and truthful receipts. | Prior live publication evidence plus release-path read-back; no private document was published. |
| Conversational task state and archive | Qualification tasks can be archived and restored while diagnostic records remain. Human-readable titles and receipt wording were improved. | Focused offline tests; browser interaction of the archive controls remains unmeasured. |
| Numerical and visual usability | Synthetic CSV missing-value fill preserved unrelated blanks and used the literal specified by the user. A synthetic two-box chart returned the adjacent titles separately from original pixels in 2.18 s. | Live synthetic release-shaped checks; the professor chart was not sent for vision inference. |
| Timer and GPIO | A three-second timer fired in 3.51 s; an authenticated GPIO action was applied and restored. Wakeword configuration and listener readiness were verified. | Pi acceptance. No physical wake utterance, microphone, audible timer, or visual inspection of GPIO output was performed. |

The candidate's focused offline suite recorded 182 passing tests, 22 skips and 108 passing subtests, with zero external connections. It includes the release's research/publication, document, citation and task-receipt mechanisms. This is focused software evidence, not the full regression suite.

The accepted report was published to [the public qualification repository](https://github.com/ercallagon/swift-weekly-research-qualification-20261204/blob/c51ecac70ebc346b8b4da60518a8220311b479d6/reports/weekly.md). The remote branch head, report bytes and citations were read back; the file is absent from the default branch. This verifies that workflow, not an aggregate benchmark success rate.

## Six-document corpus acceptance on Raspberry Pi (2026-12-05)

The frozen 1.3.21 conversational handler answered typed requests through authenticated HTTP in an isolated process on the demonstration Pi. It used the active six-document professor index and a separate task database and workspace. The 50 cases and their expected results were frozen before the first turn. Independent checks read original workbook cell XML, evaluated formulas with Decimal arithmetic, parsed directory tables from Word XML, and extracted PDF text independently. The chart title check used one owner-approved crop. Five cases remained untested because the required image or private mixed-source step was outside the approved evaluation path.

| Level | Planned | PASS | PARTIAL | FAIL | UNTESTED | Pass / scored |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Direct retrieval | 8 | 7 | 0 | 0 | 1 | 7/7 |
| Contextual reasoning | 6 | 4 | 1 | 1 | 0 | 4/6 |
| Intermediate analytics | 8 | 5 | 2 | 1 | 0 | 5/8 |
| Advanced analytics | 10 | 2 | 6 | 2 | 0 | 2/10 |
| Complex reasoning | 8 | 5 | 2 | 0 | 1 | 5/7 |
| Autonomous execution | 6 | 3 | 0 | 2 | 1 | 3/5 |
| Reliability boundaries | 4 | 0 | 1 | 1 | 2 | 0/2 |
| **Total** | **50** | **26** | **12** | **7** | **5** | **26/45 (57.8%)** |

A pass required the requested facts and sources, the complete verified artifact, or appropriate abstention or clarification. The checks covered source identity and expected answer elements. They did not separately judge entailment of every sentence. The measured panel covered 45/50 planned cases. The pass rate over all 50 planned cases was 52%. The closed local website job is included in first-attempt completion from its original instruction.

- The two actual adjacent chart roles were returned as distinct title and person pairs. The direct prerequisite and full prerequisite chain checks passed.
- The filtered CSV and analytical XLSX matched their expected headers and every row. The local website passed its browser check and authenticated byte read-back. Independent review confirmed all four required facts and an original source block. The local Markdown request was sent to the GitHub queue and did not deliver the requested local file. That queued task was not executed.
- Three false refusals occurred in 43 scored answerable cases. Two materially unsupported calculations were released in 45 scored cases (4.4%). One compared a single store as if it supplied a two-store result. The other reported net profit without the requested expenses. Two text-only boundary rechecks passed, while two answerable cases still required visual evidence. These rechecks retain their own results.
- An isolated local candidate passed four exact-prompt rechecks for basket quantity notation, both-store profit and gap, bulk literal fill, and refusal of unsupported net profit. The fill artifact matched all expected rows and columns. Tests for fresh variations and control cases ran offline. The fixes are separate from the installed score.
- For scored conversational turns, median latency was 2.92 s, p90 was 7.22 s, and maximum was 28.09 s. The local HTML worker took another 4.87 s. These timings measure software execution without voice capture, speech synthesis, or queue wait in the demonstration service.

### Fresh public web and operational checks

| Check | Result |
| --- | --- |
| Runtime clock and relative dates | The clock returned the Pi's local date, time and UTC+08:00. The seven-day news request stayed within its window, with two reports covering the same event. |
| Contextual web follow-up | Three topical, dated items were returned. Publisher dates and the related event or paper were independently checked. |
| Latest event without a year | The official source supported the launch date. The answer did not explicitly name the mission. |
| Timestamped market data | The first quote lacked adequate timestamp and session labels. The follow-up returned unrelated earnings data. The local quote routing correction passed a fixture test. Both live direct-feed rechecks abstained with search disabled, so market-source availability remains open. |
| Mixed document and web | The fresh synthetic case refused on the first route. The rephrased request reached the combined route and encountered provider rate limiting. The existing offline test verified the distinct timeout fallback once on identical evidence. |
| Publication and task state | The new ambiguous request asked for a destination and queued nothing. Offline checks exercised scoped approval, exact destination, interrupted recovery and truthful status. The previously approved public research artifact was read back at its immutable commit with five citation URLs. |
| Running Pi | Signed dashboard and IP fallback returned 200, and the unsigned API returned 401. The active collection, credential and TLS fingerprints matched the installed qualification snapshot. The installed checksum and prerequisites passed Swift doctor. Echo cancellation, wake listener readiness, timer history, rollback availability and manual startup were verified by inspection. The earlier installed GPIO and timer actions remain the hardware evidence. |

The corpus, fresh web, and candidate checks together used **$0.19862 billed OpenRouter spend** with **$0.20621 accounted** including an unsettled reservation, and **12 Tavily credits**. The submission includes aggregate evaluation evidence. The corpus prompts, values, traces and private artifacts remain local. This panel measures the chosen six documents and the frozen release path. The WSL benchmark below used a separate matched public dataset. Unseen generalization, the full class-v1 protocol and live room acoustics remain open.

### Independent synthetic reliability controls

A separate four-case synthetic run on the same conversational handler passed its answerable control and both unsupported requests. The false-premise case hit two provider timeouts and returned an execution error after 37.44 s. The three successful cases took 1.81–2.44 s. These results are outside the 50-case corpus panel. Total closeout spend including the synthetic run was **$0.20134 billed** and **$0.22150 accounted**, with **12 Tavily credits**.

## Pre-install live web and publication qualification

These compact live checks were run on a release-shaped pre-install candidate on 2026-12-04. They are workflow evidence, not an unseen benchmark and not a second installed 1.3.21 run. Their full scope and provider accounting are in [STATUS.md](STATUS.md#isolated-web-and-execution-qualification-2026-12-04).

| Scenario | Result | Boundary |
| --- | --- | --- |
| Deep-learning news in the prior seven days | Five dated items passed the source/date check on recheck. | One live candidate run; the first attempt abstained on a noisy search. |
| Latest US Senate election results, year omitted | The query resolved the latest cycle and correctly identified control; a later recheck surfaced a complete split. | One live candidate run; this does not establish future-cycle freshness. |
| Fresh document plus current web question | The answer joined the synthetic document fact with the current official source in 4.56 s. | Candidate path; no private document egress. |
| Weekly research followed by GitHub publication | Completed in 28.14 s; public scope, requested branch, immutable commit, exact report bytes and five citations were verified remotely. | Public research only; artifact is linked above. |
| Stock quote on release-shaped laptop runtime | Partial: Nasdaq returned HTTP 403 on the pinned laptop path. The later installed Pi acceptance passed NVIDIA and AMD using its actual runtime; the web snapshot fallback remains explicitly freshness-limited. | Edge availability differed by runtime/network; Python version alone was not established as the cause. |

## Frozen 1.3.21 benchmark subset on WSL (2026-12-05)

The frozen release was measured on the complete HR and Computer Science retrieval axis and on a predeclared answer subset of 24 questions. Each answer question ran in both Gold and end-to-end modes. The two answer modes used the same IDs as each other and the matched rows from the earlier `me4-baseline-dev1` panel. This is a development comparison with prior exposure to the question IDs. It supports paired comparisons for this sample.

| Offline retrieval pack | Questions | nDCG@10 | Recall@10 | p50 / p90 / max |
| --- | ---: | ---: | ---: | ---: |
| HR | 318 | 53.33% | 58.09% | 37 / 44 / 1,817 ms |
| Computer Science | 215 | 60.72% | 64.37% | 89 / 122 / 210 ms |
| Pooled, weighted by question count | 533 | 56.31% | 60.62% | 43 / 106 / 1,817 ms |

All 533 top-10 lists matched the frozen baseline, down to their order. The run reused verified warm FTS5 and BGE indexes. The maximum was the first query in the process. Runtime measurements exclude indexing. Retrieval required zero provider calls.

| Matched development panel | Fully correct | Partial | Incorrect | Abstentions | Answer p50 / p90 / max |
| --- | ---: | ---: | ---: | ---: | ---: |
| Gold, baseline `f5038c7` | 20/24 | 2 | 2 | 1 | 4.89 / 14.02 / 20.97 s |
| Gold, candidate `9a4f062` | 20/24 | 2 | 2 | 1 | 5.22 / 9.11 / 28.61 s |
| Gold, **1.3.21** | **21/24 (87.5%)** | 2 | 1 | 1 | 2.87 / 6.52 / 16.23 s |
| End to end, baseline `f5038c7` | 13/24 | 6 | 5 | 1 | 3.21 / 6.78 / 8.26 s |
| End to end, candidate `9a4f062` | 15/24 | 4 | 5 | 3 | 5.74 / 10.72 / 11.37 s |
| End to end, **1.3.21** | **16/24 (66.7%)** | 4 | 4 | 2 | 3.95 / 6.05 / 9.56 s |

Abstentions are included in Incorrect. In 1.3.21, the Gold abstention was a verification refusal and the two end-to-end abstentions reported insufficient evidence. The other two end-to-end Incorrect grades were released answers. The panel contains answerable document questions, so its abstentions measure withheld answers on answerable questions. CRAG and unanswerable-case calibration remain open.

Relative to the original baseline, Gold gained two full credits and lost one. End to end gained three and lost none. Relative to `9a4f062`, both axes gained one full credit net. Historical timings are recorded observations. The original baseline used the HTTP harness and some `9a4f062` rows reused earlier evidence, so latency differences are descriptive. The correctness differences are also descriptive on this small, previously used panel.

| 1.3.21 citation check | Gold | End to end |
| --- | ---: | ---: |
| Cited page IDs present in supplied evidence | 70/70 | 61/61 |
| Cited pages with positive graded relevance | 70/70 | 44/61 |
| Answered questions with at least one graded relevant citation | 23/23 | 21/22 |
| Text quote spans found in original page Markdown | 291/293 | 277/279 |

Quote matching applies Unicode normalization, case folding and whitespace collapse. Four spans did not match under that procedure. Graded relevance helps compare runs: the original baseline had 40/62 relevant end-to-end citations and `9a4f062` had 44/62. A page absent from the relevance set can still support a claim. The evaluation measured source identity, relevance and quote presence. Claim-level entailment was not independently judged.

OpenRouter billed approximately **$0.16901** across **79 system inference requests ($0.02675)** and **48 judge requests ($0.14226)**. The ledger peaked at **$0.22907** including in-flight reserves and recorded zero unsettled requests. All 48 answers were newly generated and graded. The run used zero Tavily searches.

### Method and reproducibility

- **Runtime.** Export the Swift 1.3.21 code revision above into an isolated directory and use the existing release x86_64 Python 3.13.5 environment. The run used WSL2 on an Intel Core i7-8665U, ONNX Runtime 1.32.0, and the cached Qdrant BGE-small-en-v1.5 quantized ONNX model at revision `aa8f8b060edb00e03bfdd08813a2949946c8ba55`. Use the release's `deploy/pi/qualification.env` profile and the frozen `me4_voice.bench_adapter.Adapter` entry points directly. No audio, HTTP transport, cold ingest, or Pi timings are included.
- **Harness and state.** Pin `me4-rag-bench` to `4babbc2248bd0fd45f2ba0fa09a5a2a666fe5ffc`. Reuse the cached HR and Computer Science ViDoRe V3 packs. Verify the prior retrieval fingerprints and copy the warm hybrid SQLite indexes to a fresh adapter state directory with the corresponding collection metadata. Update only the copied database paths. Run `Adapter.retrieve` for every question in both packs at k=10 with the network blocked. Score with CRB's `score_run` using graded, linear-gain nDCG and positive-relevance recall.
- **Predeclared answer panel.** Use only the original 25 answer IDs per pack in the saved `me4-baseline-dev1` sample. Per pack, sort by ascending SHA-256 of the UTF-8 string `swift-1.3.21-formal-v1:` followed by the question ID. In that order take the first ID of each of the seven question types, then fill to 12 with the first unused IDs in the same hash order. Alternate Computer Science and HR IDs in the run. Use the same 24 IDs in Gold and end-to-end modes. The pre-run manifest SHA-256 is `403949d0fc3e210a36557c4111db940f09467d70298b8d422c4b9db8e49b6c6b`. Keep the manifest and question-level data local.
- **Generation and grading.** Call `Adapter.answer` once per mode and question, using CRB's original gold-page context helper for Gold and production adapter retrieval for end-to-end. Preserve the adapter's normal verification and retry behavior. Inference uses the release model policy, including GLM 5.3 Flash on Wafer US for document text. Grade with the pinned CRB ViDoRe rubric and `openai/gpt-5.2` at medium reasoning. Only the judge receives the reference answer. Apply its three labels and give full credit only to Correct. Compare the same IDs against saved baseline and candidate grades.
- **Accounting.** Record elapsed time around each adapter call, including retrieval, verification and provider time when applicable. Percentiles use inclusive interpolation. Reserve before each model attempt across generation and grading, charge settled provider receipts to one ledger, and stop if another reservation would pass the ceiling. This run used a $0.48 ledger limit inside the authorized $0.50 cap. Keep credential loading, provider payloads and scoring traces local.

## Historical document benchmark results

These results are retained to show the measured trajectory and known failure modes. They used earlier candidates, samples and configurations; they are not scores for Swift 1.3.21.

| Evidence | Result | Interpretation |
| --- | --- | --- |
| Independent `fresh-dev2` panel, `46c865c` + `adef61a`, WSL, 2026-12-03 | Gold 12/20 fully correct (6 partial); end-to-end 11/20 fully correct (7 partial); CRAG truthfulness 55%, 0% hallucinated and 45% missing. Median answer latency: 5.2 s Gold, 5.0 s end-to-end, 3.3 s CRAG. | New panel excluded the earlier class-v1/dev1 questions and prior judged IDs. CS was lightly exposed; the panel is not comparable with `baseline-dev1`. |
| Matched `baseline-dev1` challenger, `6b49893`, WSL, 2026-12-03 | Gold 36/50 → 38/50; end-to-end 27/50 → 31/50; end-to-end p90 7.32 → 6.17 s at 1.25× system cost. | One end-to-end gain reused the same pack and generation path; holding that case constant gives 30/50. This is a matched historical comparison, not an unseen test. |
| Same historical run, CRAG, 60 representative questions | Truthfulness 28.33 → 38.33; hallucination 7.50% → 9.17%. On 24 untouched matched questions, truthfulness was 33.33 → 16.67 and hallucination 4.17% → 8.33%. | Targeted improvement did not generalize to the untouched CRAG subset. Do not summarize it as an overall truthfulness win. |
| L1 retrieval on 533 class-v1 questions, candidate `9a4f062` | nDCG@10: HR 53.33, CS 60.72, pooled 56.31. | Historical retrieval metric. The official class benchmark was not run. |
| Held-out ViDoRe retrieval, rounds 1–2 | On three earlier held-out packs, reported nDCG@10 / recall@10 were Pharma 56.7 / 63.0, Finance 50.9 / 57.3, and Energy 25.2 / 32.4; query p50 was 56–94 ms by pack. | Laptop, prior retrieval code and public held-out data. Energy used French documents and English questions. Not a Pi latency estimate or class-v1 result. |

The detailed protocols, revisions, baselines, negative experiments and evidence links are in [BENCHMARK.md](BENCHMARK.md), [STATUS.md](STATUS.md), and [DECISIONS.md](DECISIONS.md). The benchmark question IDs and raw answer traces remain in local ignored evidence where applicable; they are not copied into this report.

## Design choices and rejected alternatives

| Design decision | Evidence retained | Limit |
| --- | --- | --- |
| Hybrid FTS5 and BGE retrieval with selective visual hints | On one 24-site trial, lexical/semantic fusion increased target retrieval from 19/22 to 20/22; prepared visual descriptions reached 22/22. The feature stays opt-in because it sends selected page images for cloud captioning. | One small corpus; this is not a formal class score. See [DECISIONS.md](DECISIONS.md) and [STATUS.md](STATUS.md). |
| GLM for grounded text answers; Gemini for routing, vision and planning | On 12 matched fixed-evidence cases, GLM passed 11/12 strict checks and released all 36/36 required facts; Gemini passed 4/12 and released 29/36. Recorded cost was about one tenth for GLM. | Small, fixed-evidence sample; the result does not establish broader model quality or end-to-end accuracy. |
| Progressive local indexing and bounded spreadsheet calculation | A 1,553-file laptop fixture made the first file searchable in 0.7 s and 95% of native content searchable by 51.6 s, against 547 s with no visible content in the earlier path. A separate synthetic formula suite matched hand-calculated expected values for its listed operations. | Laptop fixture and synthetic formula coverage; no latency extrapolation to the Pi and no Excel-equivalence claim. |
| Reject broad evidence expansion, structured CRAG and retrieval diversification | Wider evidence added one fully correct answer on 16 historical E2E questions while increasing input cost and latency; structured CRAG degraded truthfulness on an untouched subset; MMR/source refill results were mixed. | These are revision- and sample-specific screens. Details and rollback decisions are linked from [BENCHMARK.md](BENCHMARK.md), [STATUS.md](STATUS.md) and [DECISIONS.md](DECISIONS.md). |

## Official benchmark status

The full class-v1 run remains open. Its scope includes 533 retrieval questions and 200 Gold, 200 end-to-end, and 400 CRAG answers. The WSL run covers the complete retrieval axis and a matched development answer panel with the pinned upstream ViDoRe judge. The full official protocol still requires a separate budget and its class judge credential.

## Error analysis, limitations and validity

- The release acceptance checks are small workflow checks rather than a randomized or blinded sample. They demonstrate operation and source verification, not population-level accuracy.
- The historical scored panels use different commits, evidence exposure, model configurations and question cohorts. Only named matched rows support within-panel comparisons. Pi timings, WSL timings and laptop timings are never pooled.
- The independent `fresh-dev2` scores show material omissions and missing answers. Earlier matched CRAG changes show that reduced hallucination/abstention behavior and truthfulness can move differently across subsets.
- The exact 1.3.21 corpus checks have no published question-level answer labels. Therefore precision, recall, citation accuracy and abstention rates for that corpus cannot be estimated.
- No memory/CPU profile or cold-indexing timing was collected in this acceptance. Earlier ingestion and resource measurements remain revision- and fixture-specific in [STATUS.md](STATUS.md).
- Current installed stock retrieval passed, but market-source availability and freshness can change. The fallback reports publisher/session timestamps and does not claim a real-time quote when freshness is not established.
- Text injection through the real request interface is not physical voice qualification. Wake rate, WER, acoustic latency, audible timer behavior and barge-in on the current installed release require owner-side physical measurement.
- Raspberry Pi 4 support, full official class scoring, and generated PDF/DOCX/JSON exports remain unqualified or deferred. Current generated artifacts include CSV, XLSX, Markdown and HTML/text site assets.

## Demonstration recommendation

Keep the installed Swift 1.3.21 release and its 1.3.20 rollback available. Do not deploy optional runtime changes based only on these documentation and acceptance results. Before the presentation, the owner can perform the short physical voice/peripheral check and verify the dashboard origin and microphone/speaker. Schedule the official class benchmark separately with the judge credential, local benchmark environment, a predeclared sample or approved full protocol, and its own cost authorization.
