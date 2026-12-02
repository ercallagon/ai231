# Architecture decisions

## Separate GitHub references from write authorization (2026-12-02)

Verified task receipts can resolve repository identifiers in the same conversation. Exempt only the matched identifier spans from numeric claim checks. The worker receives the current instruction and read-back repository facts. Model goals and prior commands confer no write authority. A separate explicit continuation request can resume an existing job, and repeated GitHub tool calls share the first queued job for that turn.

## Evaluate smaller prompts and connected-capability tool exposure separately

Consolidate the connected-capability tool exposure commit `70c9ee0`. Hold router compression `5fbe2d5`: matched live chat and contextual follow-up passed, but the independent document and IEA clauses entered the five-call agent path instead of the two-call combined path. Keep full saved web evidence because short projections lost late-page supporting spans. Preserve the durable task handoff because removing repeated goal facts saved only 50–52 estimated input tokens in two real task traces. [Comparison](PROMPT-CONTEXT-COMPARISON.md)

## Consolidate the accepted WSL iterations as 1.3.9; park combined answering and vLLM (2026-12-02)

Accept seven focused changes, each measured on the Corvane 1.3.8 index against its own baseline: greyscale OCR, the data route keeping the user's words, named-file local routing, min/max record retrieval, pixel answers for numeric questions about pictures, OCR-tolerant quote verification, and the named-table fast path. Cited locators and dates now excuse only the exact phrase in the cited passage, never a bare number, so no figure can be supported by a page, slide or date number. Combined document+web answering stays on the existing one-shot synthesis: the two-part design answered table+web but not text+web, and it changed the search-count and credit-accounting contracts. The HPC vLLM switch stays off the release line because the transport blocks grounded requests. Latency: the web route's freshness loop (7.4 s for a "latest" question) is deliberate and unchanged.

## Keep a vector when appended OCR cannot change its BGE input (2026-12-02)

When a passage's embedding input already reaches BGE-small's 512-token limit, appended OCR text is truncated away, so recomputing that vector is redundant. Keep the vector in that case. The Astronomy A/B removed 158 computations, and the result was byte-identical even across a SIGKILL and resume. The broader option of deferring embeddings until OCR finishes stays rejected, because it would delay early semantic coverage.

## Accept cold readiness on 1.3.6 and keep the ingest scheduling (2026-12-02)

The no-seed Pi run replaces the rejected seeded 1.3.5 run as the cold-readiness evidence. Every checkpoint answer was correct, and the corpus completed in 61.2 min within the production scope. The upload-inclusive ten-minute point was not sampled with questions, which is recorded as a gap rather than repeated. About 30% of vectors were recomputed after OCR changed their text. Deferring them would change scheduling that the readiness evidence now covers, so it is left for after submission.

## Send whole gold pages in benchmark gold mode; keep page images off (2026-12-02)

Gold mode keeps up to 48k characters because crb supplies only relevant pages, and the 24k cut removed supplied evidence (BENCHMARK Round 12). End-to-end mode keeps 24k (Round 11). Attaching the first two gold page images to visual-content questions did not change correctness (3 against 3 of 12) and added 2.1 s at the median, so it stays off.

## Keep Gemini 3.1 Flash Lite and the current evidence depth (2026-12-02)

Ranked passages that fill the context budget raise gold-page coverage substantially offline (synthesis 36% to 57%), but on matched questions they did not raise correctness. Gemini 3.8 Flash, Claude Haiku 5.5 and DeepSeek V4 Flash did not beat Flash Lite on gold pages, with or without verification (BENCHMARK Round 9). Neither change is made.

## Keep the quote-verified written answer for synthesis (2026-12-02)

Claim-level verification (ALCE/VeriCite pattern) and query decomposition were tested on fresh held-out synthesis questions (BENCHMARK Round 8). Neither improved correctness or gold-page recall. The champion matched the unverified ceiling with fewer incorrect answers, so no change is made.

## General verification before benchmark scoring (2026-12-02)

**Benchmark-only policy (`b32ef27`), kept as evidence on branch `codex/bench-answer-policy-experiment` and never released.** Returning drafts that only verification refused raised ViDoRe end-to-end correct from 17% to 47% on 30 held-out questions. It would make the adapter less strict than Swift's own answers. The owner directed that no benchmark-only relaxation be published, and me4-rag-bench stays an independent final evaluator.

**General verifier corrections, on branch `codex/verifier-false-rejections`, not promoted.**
- *Quote length.* An exact quote may run up to 1,200 characters.
- *OCR damage.* A quoted word may differ from its source by OCR damage: one or two letters, never a figure, a negation or a qualifier, and at most one word in eight. The source's text then becomes the verified quote.
- *Line-broken hyphens.* These match their joined form.
- *Dates.* A day or year written as a date may come from the cited page.

Offline replay of 60 recorded held-out questions recovered 11 refused answers, each supported on inspection, and dropped no accepted answer. The matched live run on 60 fresh questions (production written style) did not confirm a correctness gain:

| Verifier | Correct | Partial | Missing | Incorrect |
| --- | --- | --- | --- | --- |
| Committed | 18 | 15 | 25 | 2 |
| Corrected | 17 | 15 | 22 | 6 |

The new rules accounted for only 4 answers: 1 correct, 2 partial and 1 incorrect, wrong on its comparison and not on an admitted figure. The extra incorrect answers otherwise came from run-to-run variation. Promotion requires a substantial measured gain, so `main` keeps the committed verifier.

## Close the blind illustration screen for this release

Retain `a742abc`. Document-diverse front-matter metadata and retrieval-ranked neighboring pages, alone and combined, found zero of four new textless targets at eight proposals and missed both Wood controls. Reject these proposal paths even though their metadata overhead is small. Keep prior selective captions as an opt-in retrieval aid and retain exact original-pixel citation verification. Proceed with the local code-only candidate and carry blind visual coverage as a release limitation. See [HANDOVER](HANDOVER.md#final-blind-illustration-screen-and-release-preparation).

## Qualify facing-page selection against repeated book titles

Accept the bounded in-book caption disambiguation. The 1.3.5 probe ranked both native captions first and lost them at the uniqueness check. The candidate inspected native headings and adjacency, recovered both physical originals in one live visual call each, and preserved the ambiguity and image limits. Keep the existing retrieval and visual verification paths. See [HANDOVER](HANDOVER.md#nasa-facing-page-recovery-on-the-full-marrowfen-index).

## Retain ingestion resource isolation after the Pi responsiveness check

Resolve the apparent dashboard failure as monitor accounting. In the earlier run, all 18 attempted requests succeeded and 21 resource rows omitted HTTP. The matched BGE and OCR probes returned 323/323 HTTPS replies. BGE raised hybrid retrieval p95 from 110 to 295 ms under higher CPU load. Status p95 stayed below 67 ms, the original locator remained rank 1, and the index stayed readable. Keep the existing limits and worker scheduling. Apply the monitor correction in the ignored runner and retain the longer cold-run and provider-latency gates. See [HANDOVER](HANDOVER.md#pi-responsiveness-during-paused-marrowfen-enrichment).

## Champion–challenger follow-up for mixed research and durable artifacts

Accept the narrowly scoped candidate for source control. Clarify the existing combined routing rule and exclude only references to verified source metadata from the artifact goal's numeric check. The idle Pi comparison cut mixed model calls from six to three. The exact live artifact payload reproduces the old locator rejection, and the candidate produced a local artifact with both original citations and a passing factual audit. Retain the installed 1.3.5 release until the next deployment decision. Cold readiness, contention and blind visual coverage remain separate qualification gates. See [HANDOVER](HANDOVER.md#swift-135-mixed-research-and-artifact-follow-up-2026-12-02).

## Reject the 1.3.5 qualification as a cold-readiness gate

Do not treat the 2026-12-02 Pi run as a fresh-processing pass: its ingestion command supplied the paused 1.3.4 database as `--seed`, and the production code adopts matching OCR and BGE vectors. Read-only counts prove 1,056 vectors and OCR for 8/13 files were reusable. Preserve both imports and the resumable checkpoint; do not delete or overwrite either. Before the official benchmark, run one isolated no-seed index and verify zero adopted vectors/OCR. Separately, the live mixed-source call did not complete, the artifact request exhausted eight model rounds with repeated task-start failures, and blind NASA/book discovery abstained. Keep the current champion and deployment unchanged while these acceptance gaps remain. See the dated evidence in HANDOVER and ignored `scratch/marrowfen-1.3.5/`.

## Retain BGE after the matched serial Pi comparison

Reject serial Arctic INT8 for the consolidated release. Its throughput, memory and read-latency gains did not preserve final retrieval on a held-out paraphrase. Keep the existing three-thread BGE writer, original model digest and checkpoint format. This selection avoids an index migration. Do not infer whole-corpus readiness from the bounded comparison.

## Qualify the Arctic memory option under actual Pi contention

Retain BGE and durable interleaving in production. Both ARM Arctic configurations passed the small evidence and safety checks. Two OCR workers improved milestone completion but did not advance first scan availability and increased foreground latency with limited soft-limit headroom. Do not promote this combined configuration. Keep arena-disabled serial Arctic as a candidate. Require matched early coverage against the incumbent and persist the exact model identity per index before any future model switch. Existing BGE vectors must stay in their original space.

## Use native caption adjacency for verified visual proposals

Promote the bounded facing-page path into the existing answer implementation. Keep the caption outside citations and retain the original image page as pixel evidence. Preserve the established visual precedence and budgets. Defer blind book production lookup. A faster embedded JPEG2000 preview lost relevant page evidence, and full page composites remain too slow on the tested book. Keep compressed image metadata only as a cheap proposal candidate until document selection and held-out long-book recall qualify.

## Retain the visual champion and qualify facing-page proposals

Keep local FTS5/BGE, selective OCR, named-page and short-cover resolution, and the existing two-original-pixel answer path. Recommend a narrow facing-page proposal for Luna when one uniquely retrieved native caption names a plate but contains no figure itself. On two real NASA controls, the figure-only path rejected both caption pages. The facing-page prototype recovered both exact image pages within two slots, without cloud preprocessing or extra model inference. This qualifies the proposal and rendering only.

Defer multimodal reranking until an independent eight-page proposal set recovers the known blind illustrated-book target. The measured pool missed it even though CLIP ranked it first with the full sample available. Defer bulk hosted embeddings and captions. Selective automatic captions remain the backstop candidate for a small, independently chosen page set, especially for the textless illustration. They do not support answers or citations themselves.

## Snapshot verified evidence and audit artifacts before release

Carry original quotes and locators in the existing SQLite task request. Render exact source links in Swift code and use a separate structured verdict for factual support, independent of generated Chromium checks. Save that verdict as an existing LangGraph worker checkpoint before artifact completion or publication. Keep approval logic and recovery unchanged. This gate applies to evidence-backed builds and is bounded to generated source files.

## Keep factual status across the dependent build

Quote the clause that establishes what a value means, preserve that status in the task, and have the generator avoid inferring completion. Disregard ordered list labels in task figure verification while still checking measurements and factual numbers. The mixed live retest corrected the tested statement and queued on the first attempt. Keep source precision at the turn and treat worker artifact provenance as a separate gate. Do not treat generator-authored Chromium checks as independent fact verification.

## Enforce read dependencies before submitting a site task

Keep the native LangChain tool loop and existing durable worker. Let successful, cited reads satisfy explicitly requested document and public dependencies before queueing a build. Separate a fresh local request from stale edit or publication scope. Keep the current approval mechanism and the verified worker checks. Use the official MCP file receipt for file-level provenance. A structured source payload for durable artifacts remains deferred.

## Preserve sparse candidates during vector backfill

Use a bounded share of the existing FTS5 results alongside the leading hybrid results until text vector coverage is complete. The real partial Venus replay passed with this rule, so retain hybrid retrieval and skip blanket FTS5 fallback, embedding-provider migration and an extra reranker. Complete-index ranking is unchanged. Arctic INT8 remains deferred under the previous memory gate.

For router-resolved contextual scalar facts, verify that a selected verbatim assertion concerns the resolved subject. Reuse the existing quote retry and decline ambiguous scope. Do not add a general semantic verifier or a serial model call to every answer. Broader claim/entity verification stays open for independently justified follow-up.

## Use the incumbent combined route for independent evidence reads

Reuse the bounded reader's proven evidence-first sequence with the existing router and HTTPS acquisition. Pin source scope from the user's original turn, read original text, and synthesize public summaries and mixed answers in a single structured call. Retain the general tool harness for dependent reads, calculations and actions. The live plain named-host request and the mixed request succeeded. The final standings change passed offline only.

## Use three ONNX threads in the dedicated BGE ingest scope

Keep the existing BGE representation and checksums. Only ingestion launched with `ME4_INGEST_SCOPE=1` defaults to three threads. Query inference and unscoped ingestion retain two threads, and `ME4_BGE_THREADS` still overrides either default. The scoped Pi test measured an 18% gain with identical vectors and no memory events. Four threads gave a smaller incremental gain and would occupy all four Pi cores.

Snowflake Arctic-XS INT8 is a faster challenger and requires a separate model artifact and vectors. Keep the current BGE index and rollback path until the challenger establishes memory headroom during OCR and representative evidence coverage, including partially populated indexes. Hosted native preprocessing would add transfer, privacy and service dependencies. Selective or hierarchical indexing would change which passages have semantic coverage. Neither is needed for this compatible gain.

## Share one enrichment worker between durable OCR and BGE checkpoints

Keep BGE and the initial native and priority OCR stages. After four more vector batches, start regular OCR and allow one vector batch after each committed OCR range if native semantic work remains. Reuse the same ONNX model within the run and drain remaining vectors at the end. This keeps original evidence, index formats, and resume behavior. On 71 sampled passages, reducing batch size to eight or grouping by text length left sampled vectors unchanged but took 21.89 s and 22.22 s versus 21.67 s for the current batch size. Retain batch size 16. The measured improvement is earlier OCR access on the laptop. Pi completion time and combined peak memory need a bounded check.

## Expand verified native covers before buying visual representations

For a visual turn with a phrase match on a retrieved native cover, open at most a four-page, 8 MiB PDF and use the existing complete two-image shortlist. Keep the cover text as verified navigation, and cite only the selected original image. Recognize illustration and engraving phrasing so the coordinator reaches that path. Allow the matched cover to recover its plates even when a caption ranks the cover itself.

Keep optional saved captions as a complementary lane for genuinely textless pages. Measured generation took 17.52 s for 18 pages before encoding. Bulk captioning at that rate cannot meet the readiness budget. Hosted embeddings also missed a plate within the two-image cap, and fast retrieval did not cure the chart subject failure. Keep the full chart verification gate, native priority OCR and exact CSV. A further bounded comparison should evaluate an original-image multimodal reranker on a document-level shortlist and require valid synonym charts and wrong-series rejection on the same controls.

## Prioritize first evidence before bulk vectors or full OCR

Publish native text as before and commit one native BGE batch. Give small PDFs and standalone images a head start of up to 16 page units and a 12-second soft budget. Continue with the regular vectors and OCR passes, using the same durable page and vector checkpoints. Deliver chart and diagram pixels on demand when the source resolves. CSV exact evaluation and original citations are unchanged.

Keep two-worker OCR as a throughput option if later needed for background completion. The matched speedup was insufficient for comprehensive readiness under the new deadline. Decline CLIP for this release after the expanded visual test missed the southern plate within the image cap. Its low-resolution rendering also incurred roughly 0.42 s per sampled illustrated-book page on WSL before encoding. Do not extrapolate the earlier small CLIP win to a thousand pages. The historical automatic caption run took 58.39 s wall time at eight concurrent requests for about 90 candidates and cost $0.06449. Scope any future generation to useful regions; that rate would already exceed the full deadline for the Marrowfen census of 1,344 raster candidates. The prior Mixedbread run verified 3/3 textless targets but needed 474 s to reach full readiness on 67 MiB uploaded, including an interruption and two upload stages. Its provider disclosure and original-location constraints still apply. Neither service was called again for this work.

## Resolve named visual pages directly and supplement blind ranking with saved caption terms

Use the registered source digest and physical PDF page or PPTX slide to resolve a named location independent of FTS hits and OCR. Reuse the renderer, two-image budget, and citation checks. When one short PDF is named without a page, send its complete visual shortlist if it fits the image budget. A verified text-only cover may guide plate selection. Keep captions separate from the answer context and reserve at most one of two visual slots for an FTS5 hit from saved caption text. The source digest and locator still bind that slot to original pixels. Populate the new caption index on caption import. Existing indexes without it retain dense caption search.

The local no-caption fallback still misses genuinely blind textless targets. Caption-only retrieval was sufficient on the small human-caption test. Automatic caption generation, exact live interpretation, and full-corpus coverage remain separate gates. The historical 91-caption run totaled 409 s of provider latency and $0.06449 in reported usage. Selective captioning can complement OCR where authorized, but those timings do not justify captioning the entire corpus. Keep comprehensive OCR unchanged.

## Process raster content alongside native PDF text

Use the existing PyMuPDF/Tesseract engine with RGB. On text-dense pages, crop to the qualifying image area and blank indexed word boxes on the temporary OCR raster. Keep separate original-page provenance and the native text already indexed. Use 132 dpi for layered full-page scans, 180 dpi for partial raster figures next to native text, and 150 dpi for sparse text pages. Disable compression on the temporary PDF OCR interchange. Grayscale produced empty control outputs. PyMuPDF's built-in partial OCR preserved the OpenStax figure labels but took 9.42 and 3.74 s on the two sampled illustrated pages, with near-duplicate native text. Lower resolution and text-box overlap can still lose tiny or overlapping labels, and the existing minimum image-area gate remains. Existing committed OCR checkpoints are reused. Pixels from the original remain the source for visual answers.

## Use one plan for spreadsheet counts and shared-filter aggregates

Extend the existing data route and validated plan to request a row count alongside an ungrouped scalar aggregate on the same filtered rows. When a plain CSV exceeds the indexed prefix, run that bounded calculation against its digest-verified original with the same CSV reader and Decimal arithmetic. Preserve the index, row locators and existing executor for other plans. Full scans are capped at 128 MiB and 250,000 records, and the header must match the indexed schema. Retain DuckDB as an independent cross-check. It is available in the earlier laptop experiment environment and is absent from the deployed dependencies.

## Publish native vectors before OCR (unreleased)

Keep the SQLite writer, FTS5, BGE and PyMuPDF/Tesseract. Commit native evidence as before, publish native BGE batches, then schedule OCR by source size with a rotating eight-page PDF batch. Commit the scan cursor and evidence together. Skip PDF OCR where a substantial native text layer already exists, and embed new or changed evidence in a final pass. Hybrid retrieval uses committed vectors alongside all searchable FTS5 rows. Version the vector cache on inserts and invalidate an affected vector when its text changes. The existing knowledge-package completion gate still requires finished OCR and embedding. The dashboard shows vector coverage and committed OCR progress. Mixed text/image pages with substantial native text can still hide distinct raster labels. The fixed word threshold and Pi resource behavior need representative hardware qualification.

## Keep bounded evidence reader isolated pending live search adapter (2026-11-30)

The native LangChain reader passed three additional cached-source live turns: two mixed turns preserved source constraints and ignored unrelated conversational context in three model calls, improving on the recorded five-call incumbent mixed turn. A simple contextual web follow-up used an extra call and was slower, so the current fast path remains. Since the test reader consumed preselected synthetic pages and did not exercise live Tavily retrieval, do not integrate it into production yet. A promotion requires an authorized matched test that hands the existing research service's actual source records into the native reader, retains exact URL/date provenance, and keeps mixed turns within three model calls without degrading simple routes. [Evidence](evidence/bounded-reader-followup.json)

## Retain local retrieval for Batch 2B charts and slides (2026-11-30)

The answer slide's native table was already indexed. Matching the same deck context recovered the target with both Swift's native extraction and Docling. Adopt the context representation first, with original text and provenance isolated from retrieval metadata. Preserve both answer slides for a place shared by multiple decks. The chart miss is a candidate selection problem compounded by a subject mismatch. Reuse the current figure selector with a wider ranked window and unchanged image budget. Require the original image to support the requested series before reporting figures. These changes require implementation and answer qualification.

MiniLM improved a narrow chart rank but incurred a serial rerank and could not recover a slide outside its shortlist. Docling Office established a working local fallback for PPTX. It produced the same rankings as native extraction with context on these cases and added a separate install. Keep it available for proven extraction misses. The historical Mixedbread results establish stronger blind visual retrieval on a different corpus. Hosted originals, locator mapping, and measured latency still prevent a replacement. ColModernVBERT exceeded the existing laptop CPU memory gate on its first image. [Evidence](evidence/asterhaven-structure-spike.json)

## The swift command and one setup entry point (2026-11-29)

The owner asked for a public command, `swift start|stop|status|restart|configure|update|rollback|doctor` and `--version`, and for one setup step that runs on the Pi alone. Choices:
- **A thin front end.** `deploy/pi/swift.py` runs the installed release's `setup.py` for every lifecycle action, with `ME4_CLI=1` so its hints name `swift` commands. It reuses `setup.py`'s helpers (credential names, owner-only writes, audio detection). No installer or lifecycle logic is duplicated. Releases, hashes, checksum checks and backups stay under `~/swift-me4` and are not shown.
- **One entry point.** `curl -fsSLO …/swift.py && python3 swift.py setup`:
  - system packages;
  - the approved release from `release.json` on `main`;
  - its build and checksum checks;
  - `init` on a fresh Pi (audio devices, models, TLS, token);
  - `install` with hidden prompts for missing keys only;
  - the command itself.
  It never starts Swift. The same command upgrades an existing installation: keys and data are found and kept.
- **Self-contained on the Pi.** A Pi without a matching Python environment builds the full bundle itself with a pinned uv 0.13.7, and its SHA-256 must equal the published `full_sha256`. A Pi with the environment builds the code-only bundle against `code_sha256`. No laptop step remains.
- **Hands-free models are provisioned.** `init` downloads the GigaSpeech KWS archive and the Sherpa Silero export from their official releases. It keeps each file only if it matches the SHA-256 qualified on the Pi, and writes the keyword file and the three paths. `install` does the same for an older configuration without them. No model path is entered by hand.
- **Name conflicts.** `swift` is also the Swift language toolchain and the OpenStack client. The command is linked as `swift-me4` always. It is linked as `swift` only when no other `swift` is on `PATH` and `~/.local/bin/swift` is absent or already Swift's. Nothing foreign is overwritten.
- **Bounded disk.** After an update only the installed release, the one `rollback` restores, their environments and the latest backup are kept.
- **Unchanged:** explicit start, warm-up before ready, boot off by default (`swift configure --boot on` opts in), complete release at stop.

## Standalone hands-free (2026-11-29; laptop only, Pi not contacted)

The owner asked that an explicit `setup.py start` in voice-enabled mode listen for "Hey Swift" with no browser tab open. The change reuses what exists and adds no second audio path:
- **The same host.** `voice_server.Unattended` runs the existing Pipecat hands-free host (`voice_pipeline.handsfree`: WakeVad gate, speech MCP, `pi_ptt.capture` through `pw-record` or `arecord`, barge-in) unchanged. It is ME4's Pi hands-free session with a server-owned "socket". The ME3 voice runtime is not reused, because ME4 already replaced it with this host (DECISIONS, framework cutover).
- **One microphone owner.** It takes the existing `VoiceApp.pi_owner` slot, so a dashboard push-to-talk or a tab-owned session gets `pi_busy`, and it never takes a microphone that a tab owns.
- **The dashboard only watches and controls.** Session events go to every connected Pi dashboard. A tab that connects mid-session is told the current state. **Disarm** releases the microphone until someone arms it again or Swift restarts, and closing a tab changes nothing.
- **Start modes.** `ME4_START_MODE`, or `setup.py start --mode` for one start (a runtime file read through `EnvironmentFile=-%t/me4-voice-start.env`, removed by `stop` and by a reboot):
  - `handsfree` arms at start, and is the default when the wake assets are set;
  - `disarmed` is the earlier tab-owned behaviour;
  - `text` loads no wake models and refuses Pi audio.
- **Bounded failure.** A capture that fails within 30 s is retried at most 3 times, 5 s apart. Then readiness reports `microphone did not open` and typed use continues.
- **Stop.** The shutdown disarms before the sockets close, so the capture process ends before speech closes.

Boot behaviour is unchanged: off by default. A `boot on` start uses the configured mode.

## User-controlled lifecycle (2026-11-29; laptop only, Pi not contacted)

The Pi is a shared development device, so Swift runs only when the owner starts it. This supersedes every earlier instruction to start the services at boot (Baseline 2's "Boot recovery" gate).

- **Stopped after boot by default.** The service units have no `[Install]` section. `me4.target` groups them (`Wants=` both services, `PartOf=` from each). `setup.py boot on` (enabling the target) is the only boot start. Install and rollback never enable or start anything; `install --start` and `rollback --start` start once, on request.
- **An upgrade removes the old boot start.** Baseline 2's setup enabled both services under `default.target` with linger, which is why they came up 8 s after boot without a login. The next install disables those links and says so; an owner's `boot on` is kept.
- **Readiness is systemd's own.** The dashboard is `Type=notify`. Before `READY=1` it starts the speech MCP children, runs one local retrieval (BGE and its ONNX session, the vector matrix, SQLite pages; no model call), waits up to 60 s for the GitHub MCP reads and optional MCP services, checks that the microphone and speaker exist without opening them, and counts the restored context. `STATUS=` names any part that failed; nothing is hidden and nothing blocks typed use. Laptop (x86, offline): the first retrieval after warm-up took 11–13 ms instead of 0.69–0.77 s. Pi figures are not measured.
- **Starting never resumes an unfinished import.** An import still indexing when Swift stopped becomes "paused" and waits for **Resume** (from its checkpoints). An extraction still restarts, because it is bounded. Reason below.
- **Stop releases everything.** `setup.py stop` stops the target, both services, the echo canceller (now `PartOf=me4-pi-lan`, so it also follows a plain `systemctl` stop) and any `me4-ingest-*` scope (which run outside the dashboard's cgroup), then checks that no process remains in a Swift cgroup. `TimeoutStopSec=30` bounds a graceful stop. Data, models and indexes stay.
- **Linger keeps a started Swift alive after SSH logout.** It no longer implies a boot start, because nothing is enabled.
- **Hands-free stays armed from the dashboard.** Superseded the same day by "Standalone hands-free" above.
- **Credentials are verified, not re-entered.** `setup.py credentials` makes free, read-only requests: OpenRouter `GET /api/v1/key`, Deepgram `GET /v1/projects`, Tavily `GET /usage`, GitHub `GET /user` and repository listing. It prints acceptance and limits, never a key. Spotify is not exercised, because a refresh may rotate its token. Fine-grained GitHub permissions cannot be listed; the 2026-11-29 live run showed Pages write is missing. Laptop keys checked live: OpenRouter, Deepgram, Tavily and GitHub accepted.

**Baseline 2's resource use (owner's observation: 197% CPU, 22.3% RAM, 65.3 °C, fan 6,432 RPM; 46.6 °C after stopping).** The cause is not established, and the old deployment was not restarted. The recorded evidence points to one candidate:
- the 1,553-file `site-360` import was "left running" on 2026-11-27, and Baseline 2's upload lifecycle resumed indexing at every service start (`corpus_upload.lifecycle` at `57e7ecf065f2`);
- Baseline 2 ran that import inside the dashboard's cgroup, which sat at `memory.high` (1,538 MiB peak);
- BGE embedding uses 2 ONNX threads, consistent with about 200% CPU;
- by contrast, armed hands-free measured only 8.3% plus 3.7% for the echo canceller.

ACCEPTANCE step 1a measures the stopped, initializing, ready-idle, active and stopped-again states on the Pi.

## Live GitHub qualification (2026-11-29; laptop, bounded at $0.05)

A single bounded live run against the real account found three defects. Each was fixed at its own deterministic rule, not with new tools or prompts. A regression test covers each: [evidence](evidence/live-github-qualification.json).

- **Offer `web_research` only when a search key is configured.** Offered without one, it took the agent's rounds for "compare pallets/click and fastapi/typer", and the agent abstained instead of reading the repositories. The prompt now also names the read tools for a repository given as owner/name.
- **A name the user asks to create names the new site** (`agent.creates_repository`). A create verb, or "new", must directly precede "repository [called] NAME". Otherwise a named repository is still one to read and change. Before the fix, "Create a public repository called X containing a page" became "change existing X" and failed before any write. The user's chosen name was also dropped for new sites.
- **A site task that stopped after its repository step still produced that repository.** Example: Pages refused with HTTP 403 after the push. Such a repository now counts in `jobs.conversation_repositories`, so "change that page" reads it and "rename it" reaches it. A bare name in task context resolves only on the connected account, so the ownership rule is unchanged.

**Kept unchanged:**
- A typed, signed-in instruction ran issue, rename and release without intermediate approvals, and deletion still waited for one.
- The scope check refused an extra task the model invented, with nothing changed.
- GitHub Pages needs the fine-grained token's **Pages: read and write** permission, which is already listed in SETUP's credential table. The qualification token lacked it, so live Pages enablement remains unverified.

## Capability completion (2026-11-29; laptop only, Pi not contacted)

- **GitHub from one instruction (`github_task`).** One durable worker task per GitHub request.
  - One structured planning call proposes up to 10 operations from a fixed vocabulary of 15. It is not an open-ended agent loop with write tools.
  - Deterministic rules then check each step against the user's own words:
    - **Scope:** only repositories the instruction names, the plan creates or forks, or the conversation's earlier tasks touched.
    - **Verbs:** merge, archive, rename, close, delete/remove and run/trigger must be said.
    - **Ownership:** writes go only to the account's own repositories, except issues, comments, forks and pull requests on a named repository.
    - **Never:** force-pushes, visibility or security settings, credentials in files, and `.github/workflows` without the word "workflow" or "action".
  - Every step reads first, writes, then reads back from GitHub. A rename stays idempotent through the repository ID.
  - An invalid plan is refused, never repaired by the model.
- **Authorization.** A typed request from a signed-in dashboard (token configured) authorizes its own ordinary steps. That covers site publishing that the words ask for.
  - Spoken requests, and requests to an unauthenticated local dashboard, wait for one approval in Tasks.
  - Deletion always waits.
  - The authorization is saved with the plan digest, so retries and recovery keep it.
- **Official GitHub MCP for writes where it has a tool.**
  - It is used for `create_branch`, `create_pull_request`, `merge_pull_request`, `issue_write` (create), `add_issue_comment`, `fork_repository` and `actions_run_trigger`, with REST as the fallback.
  - REST covers what the server lacks or cannot do against GitHub's contract: Pages, releases, repository update, topics, archive, delete, and issue close (its `issue_write` update resolves the issue through GraphQL first).
  - The worker's MCP allowlist names exactly these tools.
- **Selective GitHub reads.** The agent always sees 4 read tools and gains others by keyword groups (code, tree, issues, pull requests, releases, branches, Actions logs, users), up to 22. Schema size per turn is 4.5–15.5 k characters, against 89.8 k for all 77 server tools (`experiments/mcp_tool_selection.py`). Routing accuracy under the selection was not re-measured live.
- **Optional MCP services (`mcp_services.py`) instead of per-vendor code.**
  - A private JSON file lists standards MCP servers (streamable HTTP or stdio) with an allowlist, the tools that act, the words that make them relevant, and the name of the credential's variable.
  - The dashboard holds each session in the background. A missing or failing service is reported, never fatal.
  - Arguments pass the private-detail guard, and actions are reported from the service's outcome.
  - Home Assistant's official MCP Server is the reference target. It is not tested against a real instance.
- **Spotify stays a direct Web API client,** with named search-and-play and a one-time PKCE sign-in (`spotify_auth.py`), as in ME3. There is no self-hostable official Spotify MCP server.
- **Tavily stays REST.** Quote verification needs the raw page text and per-call credit accounting; Tavily's MCP server adds a hop and no capability.
- **Time in the user's zone** (`ME4_TIMEZONE`, else the host's), as ME3 answered. The UTC answer was a regression.
- **First-time Pi setup is `setup.py init`.** It writes the template for the service account, finds the USB audio, verifies the pinned models, issues TLS and generates the token, and refuses when a configuration exists. `install`, `check` and `rollback` are unchanged.
- **No licence assigned.** The dependency and model review is in [LICENSING.md](LICENSING.md); PyMuPDF's AGPL is the deciding constraint for whoever chooses one.

## Class RAG benchmark adapter (2026-11-28; laptop only)

- Serve me4-rag-bench through `bench_adapter.py`, a stdlib HTTP adapter over Swift's progressive ingest, hybrid retrieval and pinned OpenRouter route, with one index per collection. A page's markdown is its text and its PNG is its original image; OCR runs only for empty markdown. No benchmark-only retriever or framework was added.
- Answer with `grounded.py`: a short phrase, accepted only with verbatim quotes by evidence ID. Every figure must be quoted or computed from quoted operands; a pixel reading must name an attached original image. Otherwise Swift says "I don't know". "invalid question" is allowed only in web mode (CRAG scores it −1 on a valid question).
- Stream the verified answer as one SSE delta. crb's answer is the concatenation of deltas, so unverified text cannot be retracted.
- Web mode reads only the five supplied HTML files and `query_time`. It never uses Tavily; a test enforces this.
- Prune common query words only above 20,000 passages. Held-out ViDoRe V3 packs lost up to 9.6 nDCG@10 to pruning at 2–3k passages, for about 10 ms saved.
- Quote checks ignore table pipes, emphasis, typographic quotes and dashes, and sentence punctuation at word ends. Words and figures still match exactly.
- Model calls go through `ME4_OPENROUTER_BASE` (crb's loopback proxy), with a cumulative ledger and ceiling (`ME4_BENCH_LEDGER`, `ME4_BENCH_BUDGET_USD`).
- Fuse BGE and FTS5 by score, not rank: a convex combination of min-max-normalised cosine and bm25 at equal weight over each ranking's top 100 passages, with BGE's query instruction; heading matches still fuse by reciprocal rank. Held-out nDCG@10 +2.1 to +2.8 on three domains for about 20 ms per question; stored vectors are unchanged. The weight stays at an untuned 0.5 (finance moved 54.6/53.0/48.9 at 0.4/0.5/0.6).
- Pin each benchmark collection's retrieval mode when its ingest reports. An ingest past the deadline answers with FTS5 for every question until the next `/ingest`, never switching to the hybrid mid-run; `/ingest` and `/health` declare the mode.
- Accept an elided quote ("Third quarter ... 6,361") only when every piece occurs whole-word, in order, on one source line, with skips under 400 characters that hide no negation. A label and a value quoted separately are not tied to a row; one elided row quote is.
- Keep the verified answer as one SSE delta. The answer field is about 25 of about 200 output tokens, so streaming it would save about 0.1–0.3 s and could not be retracted if a later figure fails. Reasoning effort and e2e page count are the real levers; each needs a paid A/B first.
- Give grounded answers 1,200 tokens: reasoning counts against the cap, and 3 of 50 held-out calls that reasoned for 500–670 tokens were cut off at 700. Typical reasoning (about 110 tokens) did not change with the cap.
- Never let a skip in an elided quote hide a qualifier (may, if, only, up to, approximately, at least, …) as well as a negation. Rejoin a sentence hard-wrapped across lines, but never table rows or list items. Ignore a text page that a reply lists as an image; pixel support comes only from attached images.
- Keep 5 e2e pages until a paid A/B shows answers improve. Over every held-out question, removing near-duplicates, adding neighbouring pages and boosting one document were no better than more ranked pages. Depth alone gained, at 25–60% more prompt tokens.
- Don't add a cross-encoder reranker. MiniLM-L-6 helped pharma (+1.9 to +4.4 nDCG@10) but hurt finance tables (49.3 → 39.6) and adds 1.2–2.8 s per question on the laptop. Larger embedders would multiply Pi ingest time.

## Document answers and tables (Round 4, 2026-11-28; laptop only)

- **Written answers for in-depth questions.** Answer in-depth document questions with a written answer verified like the benchmark's (`grounded.answer`, `complete` style). In-depth means explain, describe, why, compare, list, summarise or differ; "how" followed by a verb; or 12+ words, judged on a follow-up's current question.
  - The answer has at most 120 words and six verbatim quotes, each cited by file and locator and rechecked against the original. Every figure must be quoted or calculated, and there is one correction.
  - Lookups ("how many", "how long") keep one or two exact quotes.
  - Quotes cannot hold a six-item list or a comparison: live acceptance abstained on both.
- **Retrieval depth.** Retrieve 8 passages for in-depth questions and 6 for lookups. The benchmark keeps 5 e2e pages: Experiment C's 8-page arm answered no more questions for +42% prompt tokens.
- **Elided quotes across lines.** An elided quote may join whole source lines, or continue across lines when no piece after the first holds a figure. That is the same support as separate quotes, with the same guarded skips. A row label is never joined to another line's figure.
- **Kept bounds.** A figure every supporting quote bounds ("up to", "about", "at least", …) must keep a bound in the answer.
- **Unaligned chart series.** A quote with an evenly stepped label run followed directly by as many values is a chart's unaligned text. An answer pairing its labels with its values is refused unless it was read from an attached image. A prompt rule alone failed live.
- **Spreadsheet headers and sections.**
  - The header is the first row with two or more filled cells; lone-cell rows above it are the title.
  - A lone text label that no full row repeats is a section heading. It labels the rows beneath it in a derived Section column and ends at its total row.
  - A lookup across sections reports each section's value, never their total.
  - The progressive version is unchanged, so existing indexes keep their parse until a file is re-imported.
- **Table `change` operation.** `change` subtracts `compare_column` from `column` per matching row with Decimal arithmetic. The planner sees every distinct label of a table's first column, up to 40.
- **Router call stays** (superseded for plain document questions by the Round 5 fast path). Don't start the documents answer from the router's stream, or speculatively beside it. Recorded live streams end 84–148 ms after the first content, so neither saves enough to justify a second concurrency path or paying for unused answers.

## Routing, tables and visuals (Round 5, 2026-11-29; laptop only)

- **Local fast path for plain document questions.** This supersedes "Router call stays" for those questions.
  - A plain question, whose own terms (names and figures included, at least 60% of stems) are all in the top indexed passages, skips the router. Table passages go to the table executor; documents get the normal verified answer.
  - The router still decides anything involving the web or the present, an action, a task, a comparison, an opinion, a follow-up, an unindexed name or figure, or a calculation over prose. An abstained fast answer also goes to the router, and the documents are not asked the same question twice.
  - Live: q01 1.82–2.39 s, against 4.26 s through the router.
- **"Do the documents agree?" stays on the documents path.** One hybrid retrieval ranked both documents' passages first for f04. The router sent it to combined or replied invalidly, and the agent searched the wrong file (16.5 s).
- **Combined falls back to documents when web is off,** like the web route.
- **Agent hints.** The agent's system prompt names the router's matched indexed files: search them first, and use the web only for what they don't answer or when the user asks for public sources. It also asks for independent lookups in one step. Tools still run one at a time.
- **Table row operations and named sections.**
  - `row_sum` and `row_average` work across 2–24 numeric columns per row, with Decimal arithmetic and the operands shown.
  - When matched rows span sections, a word only one heading has picks that section ("period-end", "end of"). Calculation words never pick one. Otherwise every section is listed.
- **Spreadsheet re-parse by stamp.** `progressive_sources.parser` records `tables.PARSER` for each spreadsheet. An index from before the stamp gains the column, and the next ingest re-parses only spreadsheets with another stamp. Bump `PARSER` whenever the table parse changes. The progressive `VERSION` stays as it is, so no other file is re-read.
- **Uncaptioned figure pages answer from pixels.** With visual answers opted in, a visual question sends the top two retrieved pages to the original-image path when the PDF page is a raster or vector figure, or the slide is a picture slide with no body text. Captions are no longer required.
- **Accounting negatives.** A parenthesised figure in a quote, "(27)" or "($1,234)", supports its negative in the answer, and only that sign.
- **Rejected for cross-document retrieval:** a per-document cap, complementary co-occurrence retrieval and rare-term boosts. On 102 held-out multi-document questions they lowered gold recall or cost single-document recall. q10's 2017 page says "MJ", which no synonym list reaches.

## Baseline 3 release candidate (2026-11-28)

- Keep Pi-native FTS5, BGE and selective OCR. Follow one exact reference code from the highest-ranked anchored record for an identified reference question. Optional hints can travel in the portable package and are verified against original file digests and page or slide positions. Only original text and pixels support answers.
- Reopen the active index for byte-identical completed uploads with verified readiness. Keep Pi-local extraction and source hashes as the reference for new or changed files. A browser-supplied enrichment package is opt-in through an operator-approved SHA-256. Check the extraction recipe and BGE and Tesseract asset hashes. Parser versions remain pinned in the release lock separately from the package format.
- Re-verify an ambiguous or direct response to an identified document follow-up before returning or streaming it. The agent reports abstention when its evidence tools return no verified sources. A typed HTTP turn shares one ID with the coordinator and diagnostics. Live combined first-party source selection still needs qualification.
- Include active and in-flight corpus pointers and consistent SQLite snapshots in the existing installer backup. Checkpoint the corresponding stage scope first. Rollback keeps newer corpus snapshots separately and leaves originals and archives in place. The approved code-only candidate is ready for the Pi once LAN access is restored.

| Decision | Behavior and qualification |
| --- | --- |
| Pi-hosted services | Aiohttp serves the dashboard on authenticated HTTPS. Chromium sends Start and Stop over the existing WebSocket. USB capture and playback stay on the Pi. Systemd runs the dashboard and research worker as lingering user services. A live voice turn and a real reboot were verified separately. |
| ZIP intake | The browser streams the original archive to the Pi. The validated extractor preserves nested paths and reports skipped files. Each accepted import has its own originals and database. The previous corpus remains active until the new one has searchable passages. |
| Progressive local retrieval | Native text and tables publish first, in commits of 32 files or 1 s, so each batch is searchable at once (laptop site-360, 1,553 files: first file 0.7 s, 95% at 51.6 s, against 547 s with nothing visible under Baseline 2). A side table `progressive_passages(path, rowid, locator, embed)` replaces scans of FTS5 UNINDEXED columns, which had cost 418 of those 547 s. Selective Tesseract OCR and quantized CPU BGE follow. Spreadsheet row groups are never embedded (`embed=0`, 62k of 71k site-360 passages; they stay in FTS5 and the exact table executor). Large lexical queries skip words found in over 5% of passages (p50 344 → 87 ms, same hits). Completed indexes fuse lexical and semantic ranks; each passage keeps its file digest and location. Status reports `indexing`, with N of M files pending, until native work finishes. Superseded 2026-11-28 (Baseline 3). |
| Original-source answers | Gemini 3.1 Flash Lite through OpenRouter selects exact text excerpts by evidence ID. Swift checks the original digest and quote before answering. The opt-in CLI visual path uses verified original pixels. Imported visual descriptions help retrieval and stay outside the answer context. |
| Web research and jobs | Tavily supplies web evidence and source URLs. An OpenRouter call selects verifiable quotes. The SQLite worker preserves job IDs and completed stages. An interrupted provider call waits for explicit retry because its outcome may be unknown. |
| Shared turn routing | The dashboard composer and finalized voice transcripts use one coordinator in the existing HTTPS server. Keep explicit document and web APIs and the supervised worker. Resolve basic arithmetic and UTC time locally. Other turns use one routing decision, then the chosen pipeline's bounded evidence selection; requests that combine capabilities go to the agent route. Tavily receives a numbered clause from the current question. Combined answers require one verified quote from each source type. The open dashboard can supply one previous answered question. |
| Speech MCP | The dashboard owns one local stdio client per speech service using the official Python SDK. The services reuse ME4's Deepgram adapters and ME3's open, append or pull, finish, and cancel pattern. The host owns capture, turn boundaries, the shared agent, and playback. A session ID and turn request ID tie speech results and timings to the same operation. SDK children start on demand and share the dashboard's service lifecycle. |
| Hands-free microphone ownership | The authenticated Pi dashboard can arm the same ALSA input used by push-to-talk. Exactly one dashboard socket owns that input. Local Sherpa spotting and Silero segmentation admit a bounded utterance to the existing MCP services and shared coordinator. Silence returns the session to wake listening, and disarm or disconnect releases capture and cancels the current voice operation. Without echo control, the host holds admission during replies. |
| Wake-once sessions and speech barge-in | Keep ME3's PipeWire contract: `libpipewire-module-echo-cancel` with `aec/libspa-aec-webrtc` at 48 kHz mono and WebRTC defaults. One `pipewire` client service hosts it, like Debian's filter-chain service. Swift records `me4.aec.source` and plays `me4.aec.sink`, which is the echo reference, through `pw-record` and `pw-play` with the Communication role and no device fallback. “Hey Swift” opens a session, and later questions need no wake phrase. The session ends after 60 seconds without speech (ME3's default, configurable), or on ME3's spoken exits: “goodbye”, “end session”, “end conversation”, “that's all”, and “stop listening”. “Stop”, “stop speaking”, and “stop talking” end the reply without a model call. Listening uses ME3's Silero settings: confidence 0.7, 0.16 s start, 0.4 s stop. While Swift thinks or speaks, a second Silero detector at 0.9 confirms a speech onset on the echo-cancelled input. ME3's 0.7 admitted a residual-echo burst in the Pi replay, and 0.8 was borderline. The listening VAD's segment, which already holds the onset, becomes the next question. Echo-only segments heard during a reply are discarded. Barge-in follows ME3's interrupt order: cancel the turn before any await, stop the speaker, fence late PCM, and start the next turn only after the old ASR and TTS operations close. The interrupted reply is dropped, and the user's finalized question stays follow-up context, as in ME3's history. Python AEC packages are not used. Startup refuses `--pi-echo-cancel` unless both devices are PipeWire echo-cancel nodes. ALSA push-to-talk and half-duplex hands-free stay unchanged. |
| Streaming hands-free ASR | Hands-free conversation runs on Pipecat 1.15 (`voice_pipeline.py`, cut over 2026-11-26): audio and transcription frames, the reply as an LLM response spoken unit by unit, interruption propagation (queued audio dropped, synthesis and playback cancelled), and processor tasks. Swift supplies the wake and voice gate, the speech MCP services as Pipecat STT and TTS, the turn policy and one speaker per reply. Pipecat's own VAD, Smart Turn, LLM services and context memory are not used. Recorded room replays through both hosts were event-identical (28/28), with 0 stale bytes. Live: 0 errors, 5/5 barge-ins, and the host's share of first audio +60 ms (gate +150 ms). Push-to-talk and browser turns keep the single-turn path into the same `VoiceApp.turn`. ASR follows ME3's onset streaming. WakeVad emits the turn from a 0.64 s onset ring (ME3's value; 1 s after a barge-in) and then each frame. The host feeds a queue to one Deepgram stream, so capture never awaits MCP, and finalizes at the VAD endpoint. Within a session, the next stream opens at the wake and after each endpoint, like the browser push-to-talk path. It is checked with `usable()` at onset and replaced if dropped. No stream is held while waiting for the wake. Live recorded turns improved from 14.6% to 3.7% word errors and from 2.81 s to 0.51 s median endpoint-to-transcript. Post-endpoint bursts misheard words, and sending one whole message left Finalize unacknowledged for 5 s. Keep ME3's 0.4 s VAD stop. Both recordings segmented identically at 0.9 s, and the observed split was a 1.04 s pause. Barge-in stays on Silero 0.9 over echo-cancelled input rather than ME3's ASR-text confirmation, which would be slower. Cited answers are not streamed before quote verification. |
| Answer output streaming | Cited, document, web and agent answers are verified first and then spoken as one unit. A direct, uncited answer streams from the router: once the route reads `direct`, each sentence is spoken as soon as it is complete and passes the speech gate. A sentence with a figure the user didn't say, or with an action claim, holds the rest until the whole reply is checked. Computed questions never stream. Removing the gate fails a test. Live (2026-11-25, scripted router) direct answers started a median 334 ms earlier. No spoken acknowledgement: measured live, it played at p50 2.95 s and delayed the answer by 0.66 s, so it was removed (2026-11-26). |
| Routing inputs and missing capabilities | The router sees which indexed files contain the user's own words (file, locator, matched words; never document text), whether web research is configured, and the last three turns. Without web credentials, a web-routed question that matches indexed files is answered only from verified document quotes; otherwise Swift states the limitation. A web failure is an abstention. Live routing accuracy needs a bounded live A/B on frozen cases. |
| Conversation context | The server owns context: a 32-hex conversation ID from the dashboard (or the hands-free wake session) keys at most 12 turns for 24 hours in the jobs database. The router receives the last three, with answers truncated. A barged-in turn keeps the question and drops the unheard reply, as in ME3. The legacy `previous_question` field still works when no ID is sent. |
| Agent tasks | The SQLite jobs table stays the queue and registry: claim, heartbeat, cancel, retry, approvals, error codes. Every task runs on LangGraph's durable functional API (`task_graph.py`): each step is a checkpointed `@task`, with SqliteSaver in synchronous durability in an owner-only database beside the jobs database. A consequential step pauses with `interrupt()` until a person approves exactly that plan's digest. Swift keeps its own rule: an external call's intent is durable before the call, so an unknown outcome waits for an explicit retry. A checkpoint from another task-code version is never resumed (`engine_changed`). Recorded step outputs from older workers are reused. Cancellation is immediate when a task is not running and happens at the next step when it is. `kill -9` at every site-task step and the live durable workflow (11/11) qualified it. Cut over 2026-11-26. |
| Site tasks and GitHub | Port ME3's site-to-Pages workflow as one registered task kind on Swift's LangGraph task engine (Agent tasks). The shared router starts it, and every write is approved against an exact plan digest. Writes prefer the official GitHub MCP server's `create_repository` and `push_files`; REST is the fallback, covers Pages, and performs all readbacks. Each write reads back first so a retry is idempotent. Publication counts as verified only when the build matches the pushed commit and the anonymously fetched page matches. ME3's shared artifact branch and gallery are not reproduced: each site gets its own repository and Pages source. |
| Office formats and tables | Read DOCX and XLSX with bounded stdlib OOXML parsing (no new Pi dependency) and CSV with the csv module. Tables are stored as typed rows in the index database. Calculations use a validated plan, never SQL from the model, executed with Decimal and cited by sheet and row. DuckDB was not adopted: it could not be executed here, and SQLite plus Decimal is exact at demo scale (re-evaluate above 50,000 rows). |
| GitHub MCP server | Qualified the released official `github-mcp-server` v2.1.0 against the offline fake API (loopback Enterprise-Server host). Start it with `GITHUB_TOOLS=get_me,create_repository,push_files` only. Pages stays on REST because no toolset offers it. Treat MCP write errors as unknown outcomes and read back before retrying. Pin releases at least two weeks old and verify the checksum. |
| Artifact testing | Generated sites carry behaviour checks executed in sandboxed headless Chromium over the DevTools protocol. One repair is allowed, judged by the original checks. |
| Device actions | Restore ME3's light, display, timer, alarm, reminder, weather and music functions in one owner with durable, idempotent receipts. Use a no-model fast route plus a router `action` enum for paraphrases. Simulated output by default; gpiozero/lgpio only with `ME4_DEVICE_BACKEND=pi`; unavailable hardware is reported, never simulated. Calls and messages stay experimental and are never executed. |
| Photos and scans | Index PNG/JPEG through the existing Tesseract OCR stage (locator `image`) with header-validated size limits and downscaling; no new OCR or vision component. Malformed OOXML (`KeyError`) is a per-file failure. |
| Task awareness | The server resolves task status, continue, stop and finished requests from durable jobs (fast phrases, then a router `task_status` route with an ID-free task list). Only explicit requests cancel; ambiguity asks. Job claims are atomic. |
| Barge threshold | 0.85 on echo-cancelled input (from 0.9): same +40 dB echo margin in the sweep, and it catches a short double-talk word that 0.9 missed in most replay alignments of the Pi room recording. |
| Research freshness | Date pages only from publisher metadata or cued header lines, never footers or body text. Hard windows only for named periods. "Latest" needs dated evidence: one newer-source search, then an answer that states its age, or a decline when undated. A quote naming another year never answers. Searches adapt to what the evidence lacks, within global safeguards per question: 4 searches, 5 quote selections, 5 Tavily credits and 25 s. Searching stops at a verified answer, after two searches that add no new page, or on an error that searching again can't fix. |
| Existing-repository edits | Read with the official MCP `get_file_contents`, verified per blob SHA. Push only changed files after an approval that names them. Refuse when the head moved since the read. Never delete. |
| Steering | A mid-build change is a follow-up edit gated in the atomic claim until its base task stops, then builds on that result. No new process or scheduler. |
| Photo visual answers | Reuse the original-pixel vision path for photos when the question is visual, behind `ME4_VISUAL_ANSWERS=1`. Label every document source `ocr` or `pixels` in speech and on the dashboard. Fit the image budget with JPEG and bounded downscaling, never by dropping the image. |
| Real-model acceptance | One frozen case set and judge serve both the offline coordinator test and a capped live typed run (opt-in `--authorized`, hard caps on requests, tokens, cost and searches). A prompt A/B happens only after a demonstrated routing failure. |
| Task safety in conversation | Swift never throws work away on ambiguous words. A router-chosen cancel runs only when the words name stopping a task. Otherwise Swift asks, and only yes to its own question stops it. Direct answers never report actions. This was chosen over a prompt rule after a live A/B showed the rule had no effect (6/16 unintended cancels either way). |
| Pi deployment | One idempotent `deploy/pi/setup.py` deploys an approved commit, staged under `~/swift-me4/releases/` from the standalone bundle that `deploy/pi/build_release.py` makes: the commit's code plus every aarch64 wheel. The environment is built offline from those wheels only, each checked against `requirements-aarch64.lock` (140 packages, hashes; docopt's wheel is rebuilt reproducibly from its hashed sdist). Credentials live in per-provider owner-only files under `~/.config/me4-voice/credentials/`, loaded by one drop-in per service. The switch happens only after preflight and the ARM64 tests pass under the worker's limits, and never while background tasks are unfinished. Backups, including LangGraph's task checkpoints, are taken with the services stopped. Rollback is automatic when unhealthy and restores the checkpoints with the jobs database. Data stays where it is. |
| Agent harness | LangChain v1 `create_agent` on LangGraph runs the router's `agent` route (`harness.py`), superseding the hand-written loop and the 2026-11-24 rejection, whose 102 MB figure was never measured on ME4. The router and verified single-capability pipelines stay the fast path. Swift's rules are middleware and tool state (`agent_loop.Loop`): the leak guard on model-written web queries, figures only from tool results with one correction, receipts in Swift's words, `NO_ACTION`, plain speech, serialized tools, and the interruption check before every model call and tool. Limits are LangChain's (8 model calls, 12 tool calls) plus 90 s and 80k tokens. Read-only GitHub tools come from the official MCP server through LangChain's MCP adapter whenever GitHub is configured. No LangSmith tracing. Live same-model A/B (2026-11-26): typed 27/27 on both, multi-step 15/16 against 14/16 (provider and planner variance), documents 10/10, at equal cost. Cut over 2026-11-26; there is no switch. |
| Provider spend | Each turn reports `cost_usd` and `search_credits`, summed over every provider call it made. The conversation store keeps a 60-day daily UTC ledger, beside turns that expire after 24 h. The dashboard shows today and the last 7 days. It is visibility only, not a spending cap; provider-side limits stay the hard stop. |
| Same-model provider fallback | OpenRouter requests pin Gemini 3.1 Flash Lite with `order`/`only` = AI Studio then Vertex, `allow_fallbacks`, and `require_parameters`. There are no custom retries, the model never changes, and each turn records the provider that served it. Live: 20/20 served by AI Studio. |
| Router grounding rules | Evidence follow-ups are probed with the previous question (live 0/18 → 15/18). GitHub reads go to the agent only when read tools are connected. `calculate` refuses figures that no tool returned. The task route ignores unused `answer` and `task_ref` fields (Pi: the edit was refused 4/4 before the fix). |
| Official GitHub MCP handshake | fastmcp uses `mode="legacy"`, because the auto `server/discover` probe timed out after 10 s on the Pi and caused a duplicate initialize. |
| Dense retrieval on partial corpora | BGE is used whenever every non-failed file has vectors, so one corrupt file no longer disables it. The model is loaded once and keyed by file size, mtime and digest; a reload cost about 190 ms per query on the Pi. |
| Pi memory limits | The boot cmdline enables the memory cgroup, and the units enforce high/max limits (dashboard 1.5/2 GiB, worker 1/1.5 GiB). With `ME4_INGEST_SCOPE=1` each import stage runs in its own transient `systemd-run --user --scope` (MemoryHigh 1 GiB, MemoryMax 1.5 GiB, CPU and IO weight 20), so import page cache and CPU no longer count against the dashboard. Open: the laptop site-360 ingest peaked at 1.21 GiB RSS, above the scope's MemoryHigh (it throttles, does not kill); measure on the Pi. Superseded 2026-11-28 (Baseline 3). |

| Reuse of enrichment (seeds and knowledge packages) | Native text and tables are always extracted on the Pi, so it stays self-sufficient (storage option A). OCR and vectors are adopted from a seed only for the same content digest: OCR when every seed passage starts with the locally extracted native text, vectors for byte-identical text. Seeds are the upload in use (re-uploads; laptop site-24 with one file changed: 13.1 s against 128 s cold) and an optional knowledge package `.swift-index.sqlite` at the ZIP root, exported with `me4_voice --db INDEX package OUT` from the same ingest run off the Pi (option C hybrid; site-24 package 1.6 MB, seeded ingest 11.4 s, same Recall@6). Seeds open read-only with `trusted_schema=OFF`; triggers or views, or different OCR or model settings, mean nothing is adopted. Shipping a whole prebuilt index (option B) was rejected: it is 54 MB against 1.6 MB, and its native text could not be checked against the originals. |
| Failure diagnostics | Each HTTP request gets an `X-Request-ID`. A failed turn or 5xx writes one JSON `diag` line to the journal (request ID, elapsed ms, error type, innermost `me4_voice` frame, cause), never question or document text, and a 502 body returns the request ID. |
| Table grounding | A table answer abstains with `subject_not_in_table` when a specific question term (a name or code) appears in neither the table's names nor its cells, and the turn escalates to documents. This fixes the Kelp cutoff question answered from an unrelated ledger. |
| Public follow-ups after direct answers | Use the existing router and bounded conversation state to select a short public entity verbatim from the preceding successful direct answer. Verify the span before attaching it to the selected web clause. Clarify when the dependent clause has no valid subject. The C02 replay qualified this path without a separate resolver call. |
| Pi audio feedback and volume | Generate local wake, timer and alarm sounds and use the configured reply route. Defer scheduled cues until idle to avoid overlap with speech. Control and read back the physical PipeWire sink through WirePlumber, leaving the AEC route in place. |
| Routing effort | The router call uses `reasoning.effort=minimal`; quote selection and the agent keep `low`. Live A/B, 16 routing cases × 2 reps: minimal 32/32 correct, p50 about 1.0 s, max 1.2 s; low 31/32, p50 about 1.3 s, max 2.1 s, at the same cost. |
| Code-only release bundles | `build_release.py bundle REV OUT --code-only DEPLOYED_REV` ships only the application (0.6 MiB against 252 MiB) and refuses if any requirements file changed since the deployed revision. Batch fixes into one install per Pi session. |
| Smart Turn endpointing | Deferred. Pipecat 1.15 bundles Smart Turn v3.2, but the 7 recorded room turns show no premature endpoints, and qualifying it needs labelled pause data from a Pi session. WakeVad's Silero endpoint (0.4 s silence) stays. |
| Standalone execution placement | The Pi owns the runtime: `me4-pi-lan` hosts the dashboard, Pipecat voice, LangGraph/LangChain turns, ZIP intake, native parsing, Tesseract OCR, BGE embeddings, the persistent SQLite/FTS5 index, retrieval and calculations, and `me4-pi-lan-jobs` hosts durable tasks. Cloud calls (OpenRouter, Tavily, Deepgram, GitHub) are made by the Pi. The laptop is only a browser client, an optional knowledge-package builder and the release builder. With uploads enabled, the Pi now starts with no index, so a fresh device needs no laptop-built index (2026-11-28). The legacy thin-client package (`me4-pi-client`, laptop server) is marked superseded and is not installed. The check to run on the Pi is `deploy/pi/ACCEPTANCE.md` step 1a. |
| Unfamiliar visual documents | Selective one-time cloud captions, opt-in per upload and off unless `ME4_VISUAL_CAPTION_BUDGET_USD` is set. The Pi sends only selected originals to the existing OpenRouter vision model: full-page rasters, sparse vector figures, picture slides and photos, at up to 1,280 px, with zero data retention and a price cap. Each description is embedded locally with BGE as a retrieval hint, never as answer evidence: answers still read the original pixels. Captions are cached by recipe, digest and locator, carried by seeds and packages, and unconfirmed requests stay reserved. Held-out packet with no prepared hints: visual top-3 retrieval 0/4 → 4/4, original-pixel answers 4/4, missing case abstains, warm retrieval unchanged (11.8 ms), $0.0052 for 8 images, $0 to reuse. The hosted Nemotron image-embedding challenger also reached 4/4 (top two) but needs a provider call for every query (p50 1.1 s), so it was rejected. A local CLIP-class visual embedder was not adopted: it would add ARM64 RAM and model weight for a gap the captions already close. |
| First-party research | When a question asks for official, manufacturer or publisher guidance, research is restricted to the source's domain. That domain is the host the user named, or the canonical domain proposed by one minimal-effort call, accepted only when its base name exactly matches the named publisher. Tavily runs with `include_domains_mode=restrict`, and results are re-filtered on the host. Without a verifiable first-party page, Swift abstains (`first_party_unverified`) and asks for the domain instead of citing a reseller. Live: the python.org request cited docs.python.org; the combined Quince cart and Raspberry Pi 5 question cited the local note and raspberrypi.com. |

## One Swift folder on the Pi (2026-11-29)

**Decision.** Everything Swift installs lives in `~/ai231/me4-voice-document-agent`: `var/runtime` (releases, Python environments, models, the GitHub MCP binary, backups) and `var/config` (settings, credentials, TLS). Commands run as `python3 swift.py ...` from that folder; no command links are placed elsewhere. Only the systemd unit files stay in `~/.config/systemd/user`, which systemd requires. `swift.py setup` moves an installation from before 1.1 (`~/swift-me4`, `~/.config/me4-voice`) into the folder once, with Swift stopped, and rewrites the paths in the settings, backups and unit files.

**Why.** The Pi is shared with other projects; the owner requires one folder for ME4. Setup and updates run preflight only; regression tests are a developer check (`--run-tests`).

## The swift command, data in var/, integrations in setup (2026-11-29)

**Decision.** `./swift` (the release's `deploy/pi/swift.py`, executable) is the command, linked as `~/.local/bin/swift`, or `swift-me4` when another program has the name. `./swift setup` is first-time only; `swift update` installs a release without asking anything; `swift configure` manages keys, Spotify and Home Assistant. Production data lives in `var/data` and `var/log`; install copies data left under `scratch/` there (SQLite backup, stored absolute paths rewritten; evidence IDs are relative and unchanged) and leaves the scratch copy for rollback.

## Document answers: cited sentences, not copied quotes (2026-12-02, challenger, not released)

**Decision (challenger).** Gold and end-to-end document text questions use `cited.answer`. The model writes a complete plain-sentence answer over numbered evidence units (a sentence, list item or table row) and cites unit IDs per sentence. Swift rebuilds the quotes from the units and checks each sentence against only its cited source lines with grounded's unchanged figure, calculation (stated result must match; unit constants only scale), bound and chart-series checks. Failing sentences are dropped, not released. One retry for a cut-off reply. Web facts and visual questions keep grounded's short path. The verifier contract fixes (`22b689a`: glued-footnote retry, stated-result calculations, N/A means none, unit constants only scale) are isolated from the rejected adaptive-length style. A replay of 306 retained reply sets gave 0 answered→refused and 4 refused→answered.

**Why.** On omitted-fact cases, unconstrained Gemini covered 16 of 23 reference facets against 7 for the champion. Copying exact quotes is what costs coverage. Point-by-point JSON with per-point quotes and repair fell to 4 of 23 and was stopped. Cited sentences covered 8 of 23 on the same hard cases, but on a fresh matched sample they moved fully correct gold answers from 8–9 to 11–12 of 16 and abstentions from 2 to 0, with 0 wrong. This differs from the rejected Round 8 claim verification (inexact quotes caused the drops: here quotes cannot be inexact) and Round 11 extract-then-synthesize (one call, not two). Higher Gemini effort gave no gain (Round 2). Claude Sonnet 5.5 recovered 9 of 9 facets on cs-29 against 3 for Gemini, but at $0.022 and 11 s per question (about 7× cost). It is a candidate for selective escalation of explain/list questions only, and is not measured beyond one case.

**Risks.** Median answer length is 80 words (hr-30 is 446), which is long for speech. Citation validity for non-numeric claims is asserted by the model, as in grounded. An offline overlap audit of 75 released sentences found 11 with less than 60% word overlap with their cited lines; all are faithful paraphrases or hyphenation splits.

## Spoken continuation and decimal commas (2026-12-02, 1.3.12 candidate)

**Decision.**
- A long cited answer ends its spoken lead with "There is more; say continue to hear it."
- "continue", "go on" or "tell me the rest", alone, after a written document answer, reads the next verified sentences (about 70 words) from the stored conversation answer, with no model call. It repeats nothing and ends with "That is the whole answer."
- The lead and continuations split the stored answer the same way, so every sentence is heard once (tested through `agent.turn` and the conversation store).
- Figures read a decimal comma followed by one or two digits as its value ("9,6" → 9.6) in addition to its parts. A thousands separator always has three digits.

**Why.**
- A listener without a screen must be able to hear the whole answer. Re-asking would cost a model call and could change the answer.
- The held-out French energy table refused a correct "9.6 vs 7.7" answer. A replay of 752 retained reply sets showed 0 verdict changes.

**Residual (numerical scope).** ho_finance-66: the candidate releases "$7,738 million = 7,353 + 84 + 301", naming each component; the champion refused it only because of how the calculation was written. The reference uses $7.353B alone. This is an attributed, arithmetically verified total, not an unsupported claim; the verifier cannot judge which table columns the question intends.
