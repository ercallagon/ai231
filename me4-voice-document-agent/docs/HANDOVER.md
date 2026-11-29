# Handover: from the laptop-qualified release to Pi qualification and grading

Current as of 2026-11-29 (Swift 1.0.0, the `swift` command). The feature freeze is in effect: change code only to fix a defect a gate demonstrates. What was done before is in [HISTORY.md](HISTORY.md); this file is what to do next. The Baseline 3+ handover that this file replaces is in Git history (`git show 5d4d36a:me4-voice-document-agent/docs/HANDOVER.md`).

## Current state

| Item | Value |
| --- | --- |
| Source of truth | `main` of `https://github.com/ercallagon/ai231`, folder `me4-voice-document-agent/` |
| Deployable release | tag `me4-capability-rc-153c8a96e48b` → commit `153c8a96e48b6bfafc0ab3c889dcfac982746a26` (Swift 1.0.0: the `swift` command and one-step Pi setup; supersedes `me4-capability-rc-1549fb1d588d`) |
| Bundle | `swift-me4-153c8a96e48b-aarch64.tar.gz`: code only on top of `57e7ecf065f2` (requirements unchanged), 0.7 MiB; or full with 140 wheels, 249 MiB, for a Pi without the environment. `deploy/pi/release.json` on `main` names both |
| Bundle SHA-256 | code only `d89650193a7b8a3d22e7bbcfe88912848e5e558273eb6dd1d7c9f341f988ee48`; full `bf78ae228f598cf83b448943a58a02d15246b2fb7f8d770b7758dd4538f06ac0`. Reproducible: `swift setup`/`update` refuse any other |
| Lifecycle | `swift start / stop / status / restart / configure / update / rollback / doctor` ([SETUP.md](SETUP.md#operation)), a thin front end over `setup.py`. Swift is stopped after boot; setup and updates never enable or start it; a start listens for "Hey Swift" with no browser; boot start only by `swift configure --boot on`. The owner installs and starts it personally. |
| On the Pi | `57e7ecf065f2` installed and **stopped, disabled at boot** (2026-11-29 cleanup, below). The Pi is `rpi5` on the TP-Link network; its address changes with the Wi-Fi it joins. `153c8a96e48b` is staged and verified, not installed. |
| Laptop qualification of the release | full suite 456 passed, 1 skipped, 0 failed, 0 non-loopback connections (266 s). Without optional assets: 411 passed, 46 skipped, 0 failed. |
| Provider spend so far | OpenRouter $0.349264 cumulative (ledger `~/benchmarks/spend/openrouter-ledger.jsonl`, local); Tavily and Deepgram within earlier ceilings |
| Licence | unassigned, pending the owner's review ([LICENSING.md](LICENSING.md); PyMuPDF is AGPL) |

Commits on `main` after the release tag change only documentation. The bundle ships `src`, `tests`, `deploy` and the requirement files, not `docs/`, so the tag remains the deployable reference.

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

Targets for comparison: transcript finalized ≤ 0.8 s p50 (measured 0.16–0.21 s, and 0.80 s once right after a barge-in); first audio ≤ 2.5 s for direct answers and ≤ 4.5 s for cited ones. No turn logged an error. The journal had one ERROR/WARNING pair at the barge-in. Temperature stayed at 47–51 °C with no throttling.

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

### Prioritized offline follow-ups for Codex (no Pi or paid calls needed to start)

1. **Creative and long answers.** Reproduce C03 offline with a recorded router reply for "tell me a long story about lighthouses" and find why `decision()` rejects it. Then let long direct answers pass, or route them to a streamed direct-answer path. Log every turn, including interrupted ones, with route, cost and `interrupted: true`. Add a test.
2. **Spoken form of cited answers.** Remove duplicate hostnames, speak one short attribution such as "according to Wikipedia", and strip IPA, "ⓘ", brackets and markup from the spoken text only (keep the cited quote unchanged). Use the router prompt or examples to keep well-known facts on `direct`. Add unit tests on `spoken_text`.
3. **Latency of cited and agent turns.** Speak a short acknowledgement within about 1.2 s on web, agent and task routes (the F2b design rule: only when nothing substantive has played 0.65 s after the endpoint). Stream verified cited sentences. Cap search rounds and reasoning effort on the web route. Measure with the recorded C06 and C07 inputs.
4. **Wake acknowledgement and timer alerts.** Play a short local earcon on `wake_detected`, with no provider call and below the echo-canceller threshold. Speak "Your 20 seconds timer is done" through the speaker when `tick()` fires and the audio is idle (queue it after a turn otherwise). Add tests in `test_speech_mcp` and `test_devices`.
5. **Physical devices from setup.** In `swift setup` and `swift configure --devices`, detect the GPIO LED and TM1637, offer `ME4_DEVICE_BACKEND=pi`, and print the one `sudo usermod -aG gpio` step. Keep simulated as the default when nothing is attached.
6. **Task confirmation wording.** Speak one sentence when a task starts. Report status with a short task title rather than the truncated goal, and pluralize correctly.
7. **Barge-in logging.** Treat a cancelled `pw-play` write as a normal stop in the playback processor instead of an ErrorFrame.

### Not covered by batch 1

These need batch 2 or need the owner present:
- publishing the site (a public GitHub repository; needs approval, and its name `swift-build-a-simple-one` should be fixed first);
- physical LED and display (needs `ME4_DEVICE_BACKEND=pi`);
- Spotify and Home Assistant (not configured);
- an unfamiliar ZIP upload;
- the large-archive ingest;
- the lifecycle resource gates;
- the wake rate and false-wake counts.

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

1. **Pi connectivity and a read-only look.** The owner confirms the Pi is on the LAN. Then reach it with the SSH alias the owner provides; never sweep the network or retry repeatedly. Record `hostname`, `uname -m`, `python3 --version`, `free -m`, `vcgencmd measure_temp`, `vcgencmd get_throttled`, and `systemctl --user is-active me4-pi-lan me4-pi-lan-jobs me4-echo-cancel` and `is-enabled` for each. Baseline 2 was enabled at boot; if it is running, record `top -b -n1` and `systemd-cgls --user` for the load diagnosis, and stop it only with the owner's permission.
2. **Stage the approved release from GitHub** without installing it: `python3 swift.py setup --download-only`. Download `swift.py` from `main` as in SETUP.md, "First installation". It must report "downloaded and verified": the bundle matches `release.json` and every file matches `SHA256SUMS`. Then run the release's read-only `setup.py check` and the free `setup.py credentials`. **Pause here** and hand the owner the commands in SETUP.md.
3. **The owner installs and starts** (ACCEPTANCE steps 0 and 1) with `python3 swift.py setup` and `swift start`, then confirms. Afterwards check:
   - `swift status` shows ready, and `/api/status` `lifecycle` names no problem other than the unconfigured options;
   - `swift doctor` passes;
   - the journal has no traceback;
   - required credentials: OpenRouter and Deepgram. Optional: Tavily, GitHub, Spotify (`spotify_auth.py`, a one-time sign-in), and Home Assistant (`mcp-services.json`).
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
