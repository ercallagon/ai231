# Swift ME4 — Autonomous Overnight Optimization and Demo Qualification

## 0. Persistent mission and execution state

Before executing anything, save this entire prompt verbatim to:

`docs/OVERNIGHT_MISSION_20261204.md`

Treat that file as the authoritative mission specification throughout the session.

Create and maintain:

`scratch/overnight-20261204/PROGRESS.md`

Record completed objectives, current release, implemented changes, measured results, pending work, blockers, elapsed time and cumulative expenditure.

After context compaction, interruption or session recovery, reread both files before continuing. Do not repeat completed work, lose requirements or reset time and spending budgets.

Keep progress updates lightweight. Prioritize implementation and qualification over documentation.

## 1. Mission

Deliver a reliable, complete and empirically qualified Swift ME4 system for the upcoming live academic demonstration.

The user will be sleeping. Work autonomously, resolve demonstrated issues and pursue measurable intelligence, functionality, reliability and performance improvements.

Prioritize execution and efficient token usage. Reuse existing scripts, documentation, instrumentation, tests and experiment results. Avoid lengthy RCA, repeated audits and speculative optimization.

**Operating limits:**
- Maximum execution time: 5 hours.
- Maximum provider expenditure: $1.00 total, including evaluation.
- Last verified OpenRouter balance: $4.31.
- These are ceilings, not consumption targets.
- Pi access, deployment and controlled ME4 testing are authorized.

## 2. Starting configuration

Swift 1.3.13 (`afa30d5203f5`), equivalent to intelligence champion `9a4f062`, is published on main and installed directly from GitHub.

Repository: `ercallagon/ai231`
Pi: `ej@192.168.100.103`
SSH alias: `swift-pi`
Wi-Fi: Sebastian

Completed preflight:
- Laptop regression suite: 615 passed, 52 skipped, zero failures.
- Pi startup: 6.1 seconds.
- Physical wakeword, ASR, TTS and barge-in passed.
- Authenticated dashboard access passed.
- Small document ingestion: searchable within 2 seconds.
- Correct cited document answer: 1.7 seconds.
- Credentials, connectivity and deployment integrity verified.

Reuse these results. Do not repeat deployment or preflight unnecessarily.

Preserve the published release, existing Pi rollback to 1.3.12, local `6ffb985` rollback and all experimental history.

## 3. Independent realistic demonstration dataset

**Do not use existing ViDoRe and CRAG panels as the primary overnight evaluation.**

Create or download unfamiliar, publicly available or synthetic documents representative of realistic multimodal academic demonstration expectations.

Use established benchmarks such as DocVQA, ChartQA, SlideVQA, FinQA and ViDoRe as inspiration for content diversity, question types and difficulty.

Cover:
- Native and scanned PDFs.
- Tables, charts, infographics, images and diagrams.
- Technical manuals and documentation containing code.
- CSV datasets requiring filtering, aggregation and calculations.
- PPTX presentations, Markdown and text files.
- Mixed-document collections requiring cross-document reasoning.

Prefer realistic public documents supplemented by synthetic fixtures where necessary. Verify licensing, source availability and ground truth.

### Progressive dataset sizes

| Tier | Total corpus size | Purpose |
|---|---:|---|
| Small | 10–50 MB | Functional qualification |
| Medium | 100–300 MB | Primary intelligence evaluation |
| Large | 500 MB–1 GB | Ingestion and scalability qualification |

Include individual documents of varying sizes, including at least one lengthy PDF or technical manual, a substantial CSV and an image-heavy document.

Do not artificially inflate datasets using duplicate files.

Proceed to larger workloads only after smaller workloads pass. Prioritize realistic content and question diversity over sheer size.

The medium corpus is the primary intelligence evaluation dataset. The large corpus is for scalability and reliability testing, not another lengthy intelligence benchmark. Skip or defer it if it threatens completion of higher-priority qualification.

### Question preparation and evaluation

Prepare approximately 30–40 independently verified, source-backed questions BEFORE running Swift.

Include:
- Straightforward factual questions.
- Summarization and information extraction.
- Moderate numerical and comparative reasoning.
- Challenging multi-part and cross-document reasoning.
- Visual interpretation and chart/table understanding.
- Genuinely unanswerable questions.
- Natural conversational phrasing and follow-ups.

Use a balanced difficulty distribution representative of the actual live demonstration, not exclusively difficult research questions.

Separate development questions from fresh post-fix validation questions. Keep expected answers outside the indexed corpus.

Download and index the documents on the Pi itself, as required by the professor.

Measure cold ingestion duration, first-searchable time, complete hybrid-index readiness, extraction completeness and resource consumption.

Evaluate through the actual conversational runtime using injected questions or audio where appropriate, not merely the benchmark adapter.

Preserve existing benchmark panels as longitudinal anchors. Use small regression subsets where necessary, but do not repeat full benchmark runs.

## 4. Complete end-to-end functionality

Qualify actual deployed application paths.

### Dashboard and UI
- Accessibility, usability and presentation readiness.
- Upload, progress, listing, status and deletion.
- Index readiness and consistency.
- Conversation interface and task management.
- Error messages and recovery behavior.

### Document intelligence
- Pi-native downloading, extraction, ingestion and indexing.
- All supported document formats and modalities.
- Retrieval, cited answering and calculations.
- Single-document and cross-document questions.
- Summarization, comparisons, numerical and multi-part reasoning.
- Conversational follow-ups and appropriate abstention.

### Full-duplex voice
- Pipecat runtime and streaming transport.
- Wakeword, VAD, AEC, ASR and TTS.
- Barge-in and natural turn-taking.
- Consecutive questions and conversational context.
- Complete spoken answers without premature termination.
- Recovery from repeated wakewords, silence, cancellation and provider failures.
- No stale or overlapping audio.

Reuse physical voice preflight evidence. Conduct unattended software/audio injection tests where feasible.

Do not claim additional physical microphone, speaker or acoustic qualification without genuine evidence.

### Agent capabilities
- General conversation.
- Intelligent routing between document QA, research and tools.
- Web search, research, citations and follow-up research.
- All configured MCP servers, tool discovery and actual execution.
- GitHub reads, authorized writes and artifact generation.
- Durable background tasks, timers, scheduling and queue management.
- Cancellation, recovery, persistence and status reporting.
- All previously validated ME3 capabilities.

Ensure all intended services and capabilities are enabled during active runtime.

### GitHub authorization

I authorize the proposed `swift-qualification-20261204` test branch in `ercallagon/ai231`, containing one harmless synthetic qualification file and one draft pull request through the official MCP.

Do not merge. Close the draft PR and remove only the dedicated test branch afterward.

Do not publish experimental source history, broaden credentials or bypass authorization.

GitHub Pages remains a known permission limitation. Report it accurately and do not bypass it.

## 5. Demonstration acceptance criteria

These are engineering targets, not official grading requirements:

- Answerable demonstration questions: at least 80% fully correct.
- Straightforward questions: at least 90% fully correct.
- Challenging questions: credible multimodal reasoning.
- Appropriate abstention on genuinely unanswerable questions.
- Correct source citations.
- No unsupported high-confidence numerical claims.
- Warm simple conversational responses: ideally physically audible within 2 seconds.
- Warm document responses: p90 within 10 seconds.
- Reliable interruption, consecutive turns, follow-ups and task execution.
- Complete Pi-native hybrid indexing.
- Preserve official benchmark feasibility: 3,300-second cold indexing limit per pack, under 2 GiB memory and no thermal throttling.
- No crashes, OOM, stale audio or uncontrolled residual processes.

Report actual results even when targets are missed. Do not redefine acceptance criteria to manufacture a PASS.

Distinguish software-injected text, injected audio, synthesized audio and physically audible output.

## 6. Autonomous troubleshooting and optimization

Prioritize in this order:

1. Demonstration-blocking functional defects.
2. Meaningful intelligence improvements on unfamiliar documents.
3. Latency and resource efficiency.
4. UI usability and presentation readiness.

You have autonomy to:
- Resolve runtime, integration and functionality defects.
- Improve document intelligence through generalizable solutions.
- Adopt mature open-source components.
- Apply established SOTA best practices.
- Optimize unnecessary latency and resource consumption.
- Improve UI and demonstration preparedness.

For difficult intelligence failures, identify the affected RAG pipeline substage and consult relevant benchmark-winning architectures, published best practices and proven implementations.

Focus on what high-performing systems do differently at our specific weak substages, rather than adding technologies solely because they are new.

Cross-check the existing experiment ledger. Avoid repeating rejected approaches unless there is materially different evidence or methodology.

**Actual accuracy improvement is mandatory for promoting intelligence changes.**

Better extraction, retrieval metrics, additional features or passing unit tests alone do not qualify.

Use independently verified expected answers, matched before/after comparisons, correct controls and fresh validation.

Prioritize accuracy before optimizing latency for intelligence changes.

Preserve existing grounding, citations, numerical safeguards and CRAG gains. Roll back regressions.

Avoid lengthy RCA, monitoring, dependency troubleshooting and broad architectural redesign. If one solution fails, redirect to the next actionable high-impact opportunity.

Do not consume the entire session on a single stubborn defect.

## 7. Latency, reliability and lifecycle qualification

Reuse existing instrumentation.

Measure actual latency stages, including:
- ASR completion and routing.
- Retrieval and context construction.
- Generation and verification.
- TTS and first audio.
- Complete end-to-end response time.

Optimize demonstrated bottlenecks while preserving accuracy.

Verify:
- Manual start, stop and status.
- Cold startup and prewarming.
- Recovery from controlled service interruption.
- Provider error handling and connectivity recovery.
- Durable task persistence and recovery.
- Memory, CPU, temperature and disk usage.
- No unintended laptop dependency.
- Reproducible release packaging and rollback.

Perform one complete cold-start qualification after final integration.

Do not run `swift update` during the mission. Do not modify network settings, enable automatic startup or modify unrelated services.

Keep the demonstration dataset available and indexed.

The Pi is shared. Stop all ME4 services and residual processes after completion. Do not shut down the Pi itself.

## 8. Prepare the live demonstration

The professor requires a direct live demonstration without slides. Documents may be downloaded and indexed on the Pi before class.

Prepare a concise, reproducible demonstration sequence covering:
- Startup and readiness checks.
- Dashboard and voice interaction.
- Document upload and ingestion.
- Multimodal, numerical and cross-document reasoning.
- Conversational follow-ups and interruption.
- Web research.
- GitHub and configured MCP capabilities.
- Durable background tasks.
- Recovery commands for likely runtime issues.

Include representative sample questions and expected behavior, but do not restrict qualification to rehearsed questions.

Establish how Swift performs on unfamiliar questions resembling what the professor might ask.

## 9. Unattended execution safeguards

The user is sleeping. Do not wait indefinitely for input or routine approvals.

- Reuse permissions and access established during preflight.
- Use simple noninteractive commands, bounded timeouts and finite retries.
- Avoid recursive deletion and complex shell commands that trigger approvals.
- Use fresh build directories.
- Track child processes by PID; avoid the previous `pgrep -f` self-match issue.
- Serialize judge access where required to avoid lock contention.
- Reserve sufficient evaluation expenditure before generation.
- Use one shared spending budget rather than fragmented per-stage caps.
- If unavailable permissions or physical interaction block a task, record it and continue.
- Never bypass security or authorization requirements.
- Update the persistent progress file after every meaningful milestone.
- After context compaction, reread the authoritative mission file and resume from the recorded checkpoint.
- Reserve sufficient time for final qualification, reporting and cleanup.

## 10. Morning deliverables

Produce one consolidated report containing:

1. Final recommended release and implemented changes.
2. Complete functionality PASS/FAIL/BLOCKED/PENDING scorecard.
3. Independent demonstration dataset manifest, sources, sizes and verified expected answers.
4. Actual per-question results and accuracy by modality and difficulty.
5. Measured before/after intelligence improvements.
6. Ingestion throughput and scalability results across dataset tiers.
7. Retrieval, generation and end-to-end latency.
8. Pi memory, CPU, temperature and storage measurements.
9. Remaining weaknesses ranked by demonstration impact.
10. Exact commands for starting, demonstrating, recovering and stopping ME4.
11. Physical checks still requiring user participation.
12. Recommended next intelligence and performance optimization opportunities, supported by actual overnight results.
13. Total expenditure and release/rollback information.

Save the consolidated report to:

`scratch/overnight-20261204/REPORT.md`

Keep the dataset manifest, expected answers, actual responses, measurements and reproducible commands in the same clearly organized directory.

Update STATUS, DECISIONS and the experiment ledger with meaningful results.

## 11. Release and completion rules

- Preserve published main and the existing qualified release.
- Commit validated overnight fixes locally.
- Prepare reproducible deployment artifacts for successful changes.
- Do not push overnight source-code changes without separate authorization.
- No official benchmark or independent holdout access.
- No unauthorized publication or credential expansion.
- Preserve all historical benchmark results and longitudinal anchors.
- Stop safely at the five-hour or $1.00 expenditure limit.
- Finish earlier if meaningful qualification and improvements are complete.
- Record final completion status in PROGRESS.md.

**Success means a demonstrably working, reliable ME4 system, independently measured intelligence, meaningful improvements wherever achievable, and an actionable morning readiness report—not another lengthy RCA or test-only PASS.**

Save this mission specification and begin execution immediately using the completed preflight.
