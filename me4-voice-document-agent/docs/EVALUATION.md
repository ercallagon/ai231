# Swift: A Full-Duplex Multimodal Document Agent — Evaluation

| Field | Value |
| --- | --- |
| Evaluation record | 2026-12-05 (Asia/Singapore) |
| Protected release | Swift 1.3.21, code commit `2e6b1df226e41bca76932cb05d09fe23dccaaa96`, tag `me4-capability-rc-2e6b1df226e4` |
| Release metadata commit | `a26a5bf282381ce1d2e4710f2b5d58c84d4de5c6` |
| Installed runtime | Raspberry Pi 5, aarch64, Python 3.13.5 |
| Audience | Project review and academic demonstration |

## Executive summary

Swift 1.3.21 is installed on the demonstration Raspberry Pi and passed a compact release acceptance covering real professor-corpus lookups, filtered export, current web research and contextual follow-up, stock retrieval, a mixed document/web answer, research publication with verified remote artifacts, a timer, and a GPIO action. Those results establish that the tested workflows operate on the release path; they are not a formal accuracy benchmark. The injected-text checks do not qualify physical voice performance.

The official ME4 class RAG benchmark has **not** been run. The repository contains earlier, carefully labeled benchmark rounds on other revisions, but this environment lacks a usable benchmark runtime, the release's BGE-small asset, and provider credentials. The full official protocol also exceeds the overnight inference ceiling before judge costs. This report therefore separates historical benchmark measurements from 1.3.21 acceptance evidence and does not assign the release an academic score.

The recommended demonstration build remains 1.3.21. No runtime changes, dependency changes, Pi updates, or new paid provider calls were made in this evaluation pass.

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

## Pre-install live web and publication qualification

These compact live checks were run on a release-shaped pre-install candidate on 2026-12-04. They are workflow evidence, not an unseen benchmark and not a second installed 1.3.21 run. Their full scope and provider accounting are in [STATUS.md](STATUS.md#isolated-web-and-execution-qualification-2026-12-04).

| Scenario | Result | Boundary |
| --- | --- | --- |
| Deep-learning news in the prior seven days | Five dated items passed the source/date check on recheck. | One live candidate run; the first attempt abstained on a noisy search. |
| Latest US Senate election results, year omitted | The query resolved the latest cycle and correctly identified control; a later recheck surfaced a complete split. | One live candidate run; this does not establish future-cycle freshness. |
| Fresh document plus current web question | The answer joined the synthetic document fact with the current official source in 4.56 s. | Candidate path; no private document egress. |
| Weekly research followed by GitHub publication | Completed in 28.14 s; public scope, requested branch, immutable commit, exact report bytes and five citations were verified remotely. | Public research only; artifact is linked above. |
| Stock quote on release-shaped laptop runtime | Partial: Nasdaq returned HTTP 403 on the pinned laptop path. The later installed Pi acceptance passed NVIDIA and AMD using its actual runtime; the web snapshot fallback remains explicitly freshness-limited. | Edge availability differed by runtime/network; Python version alone was not established as the cause. |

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

## Official benchmark status and reproducibility

The class-v1 benchmark defines 533 retrieval questions and 200 Gold, 200 end-to-end and 400 CRAG answers. The official judge and all answer modes were not run for 1.3.21. Accordingly, no official retrieval, answer, abstention, citation, resource, cost-per-question, or aggregate task-success score is claimed for the release.

The `me4-rag-bench` source checkout and project adapter source were present, but there was no `crb` executable/installed benchmark environment, no local release dependency environment, no BGE-small model asset, and no configured provider credentials in the evaluation environment. A no-judge smoke run still requires a working Swift adapter and would not provide official answer grading. The full official run is estimated at $1.1–$1.9 for system inference plus approximately $1.90 for judging, exceeding this task's $0.75 additional inference ceiling even before the judge. No provider request, benchmark download, Pi session, or Tavily search was initiated to work around those constraints.

For a valid future run, freeze and publish the sampling protocol before generation; stratify by document type, difficulty, answerability and evidence mode; keep references and judge data out of the answer prompt; retain the official upstream scorer; and report the exact adapter/runtime revision. Report Recall@K, MRR and nDCG only where upstream outputs support them, answer grades and citation support per case, abstention confusion counts, artifact/read-back verification, latency percentiles at adequate sample size, resource metrics from the target device, and settled plus reserved cost. Keep the full official run distinct from any representative subset.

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
