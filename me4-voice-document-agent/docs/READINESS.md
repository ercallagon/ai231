# ME3-to-ME4 readiness matrix (2026-12-02)

> **Historical matrix:** the detailed tables below are a Swift 1.3.11 / 1.3.13 checkpoint from 2026-12-02. They are retained for audit history and are not the current 1.3.21 release gate. Use [STATUS.md](STATUS.md) and [EVALUATION.md](EVALUATION.md) for installed 1.3.21 evidence, exact current limitations and the open physical-voice/official-benchmark checks. Do not transfer older pass/fail labels to the current release.


## Final challenge readiness gates

Installed Pi champion is 1.3.12 (`86e40b27761f`), with the earlier rollback to 1.3.11 already verified. The frozen laptop-qualified fallback is 1.3.13 (`9468bcd10784`). This branch adds two validated laptop improvements. The release manifest still points to the frozen fallback.

| Capability | Evidence | Readiness |
| --- | --- | --- |
| Native PDF, scan, PPTX and blind chart discovery | Unfamiliar 16-file laptop corpus. Correct source in top 3 for 15/15 target locators/files across 13 supported retrieval probes. Original pixels verified for named chart measure/legend and title-plus-raster slide responses. | Small-corpus laptop pass. Uncaptioned long-book discovery remains open. |
| Exact data, multi-document synthesis and abstention | Both fresh arms returned 57 MWh with CSV rows, distinguished 34 assigned from 16 observed staff, and withheld two unsupported answers. | Laptop live pass on this packet. |
| Contextual follow-up and direct answer | Anchored dependent lookup disambiguated Leon Venn in the fresh control. Basic arithmetic matched 4. Spoken continuation and duplicate-source fallback passed offline. | Laptop pass. Acoustic follow-up and first audible answer remain unqualified for these changes. |
| Web and combined evidence | Cached IEA page, live model, original URL and local date verified. Only the public clause reached the restricted lookup. Independent CRAG sample: 3/6 fully correct, with one false-premise error and one narrow set answer. | Combined and first-party filter pass on replay. Fresh public search and CRAG robustness remain separate gates. |
| Durable tasks and artifacts | Offline browser and worker tests produced artifacts, resumed work across restart, held publication until approval and verified loopback receipts. Existing live evidence includes research-to-Pages in 99 s and scoped issue/release/delete readback. | Offline gate and prior reported live evidence. No new external writes. |
| Resource envelope and startup | 13.50 MB laptop import ready in 2.74 s, peak 396 MiB RSS. Candidate fresh query p50 2.35 s, p95 3.59 s, peak 330.4 MiB. Prior installed 1.3.12 Pi smoke ready in 1.6 s. | Laptop small corpus passes. Pi scaled cold readiness, memory and manual lifecycle smoke on the new code remain open. |
| Hardware and provider resilience | Prior Pi recordings cover wake, playback and barge-in. The laptop regression and affected-path rerun cover the software. Hardware replay assets were optional. | Physical AEC, timer and audited latency require the separate owner session. Installed champion and manual startup unchanged. |
| Official class benchmark | Six independent cases per axis reveal 5/6 gold, 2/6 E2E and 3/6 CRAG fully correct. Relevant-page recall for E2E 12/38. | Hold the official run until the full class gate is authorized and the numerical scope limitations are considered. |

[Detailed matched results and retained evidence](HANDOVER.md#final-laptop-readiness-challenge-2026-12-02).

This is the authoritative readiness record against the original requirements:
- the ME3 inherited capabilities;
- the original ME4 objectives (`Swift_ME4_Baseline_3_Autonomous_Prompt.md`, section 2);
- the final capability brief (`Swift_ME4_Final_Capability_Completion.md`, sections 2–9).

**Earlier release checkpoint.** Swift 1.3.11 (`f7453eaa7b17`) was installed and verified on the Pi. At that checkpoint, `swift rollback` returned to 1.3.10 (`2c05df97385f`). The update preserved the Corvane index and original source, task records and boot-start-off policy. [Release qualification](HANDOVER.md#swift-1311-published-and-installed-2026-12-02). The consolidated release includes:
- `8ff8dc2`: task status names the newest task;
- `31f5781`: Codex's `70c9ee0`, connected-capability tool filtering;
- `8f4ffc7`: overlapped web fallback search;
- documentation commits.

Router compression `5fbe2d5` was held, not promoted ([PROMPT-CONTEXT-COMPARISON](PROMPT-CONTEXT-COMPARISON.md)).

**Out of scope here.** Prompt and context engineering, history management and citation preservation belong to Codex's parallel work and are not reassessed.

**Method.** Existing live capabilities retain their original evidence. The 1.3.11 release gate added affected-path checks, ARM64 preflight and a minimal Pi index and durable task smoke.

**Labels**

| Label | Meaning |
| --- | --- |
| **LIVE-Pi** | Real services on the reference Pi 5 (4 GB). Physical means the owner heard or saw it. |
| **LIVE-laptop** | Real providers called from WSL. |
| **OFFLINE** | Automated tests with doubles. Proves contracts only. |
| **IMPL** | Implemented, never exercised against the real service or hardware. |
| **FAIL** / **PARTIAL** | Exercised, and the requirement was not met, or met only in part. |
| **N/A** | Not applicable, by owner decision or because there is no account or hardware. |

Evidence paths are relative to `docs/` unless noted. `B1-Cxx` refers to [pi-live-batch1.json](evidence/pi-live-batch1.json); `B2-x` refers to [pi-live-batch2.json](evidence/pi-live-batch2.json).

## 1. Inherited ME3 capabilities

| # | Requirement | Status | Evidence | Open point |
| --- | --- | --- | --- | --- |
| 1 | Speech through ASR/TTS MCP servers (Deepgram Nova-3 / Aura-2, own stdio servers) | **LIVE-Pi** physical | Every B1/B2 voice turn ran through both servers. Live room-turn replay: WER 14.6% → 3.7%, endpoint→transcript p50 0.51 s ([CAPABILITIES](CAPABILITIES.md)) | — |
| 2 | Wake word "Hey Swift" (Sherpa KWS + Silero VAD) | **LIVE-Pi** physical | B1-C01/C02 (wake-once session). B2-8a: wake chime heard. 0 false wakes in a quiet room | One missed first wake in a room trial; G20 (wakeword-only follow-up) fixed offline, Pi replay pending |
| 3 | AEC (PipeWire WebRTC echo cancel) | **LIVE-Pi** | Pi replay: 0 false interruptions at +40 dB echo margin. B2-8a: no self-interruption over the cue | AEC under ingest load not run ([STATUS](STATUS.md) Baseline 2 table) |
| 4 | Full-duplex barge-in and recovery | **LIVE-Pi** physical | B1-C03: playback stopped, no leftover audio. B2-7: story stopped on command. Room trial `c0ffee8`: 6/6 barge-ins, 0.5–0.7 s to silence | Barge-in timing on the current Pipecat host not measured |
| 5 | Multi-turn context and follow-ups | **LIVE-Pi** | B1-C02 (follow-up with no second wake). Dated web follow-ups ([CAPABILITIES](CAPABILITIES.md)) | Context engineering is Codex's |
| 6 | Conversational behaviour (acknowledgements, spoken citations, wording) | **PARTIAL** | B2-6: "Let me check that", no overlap. G21 fix on main (shorter spoken source) | G21 audible check pending. G22: STT of corpus names ("Lumen Ford") is a known limitation |
| 7 | Time, date, weather | **OFFLINE** (time LIVE-Pi via fast path) | [CAPABILITIES](CAPABILITIES.md) rows | Weather not heard on the Pi; low risk (Open-Meteo, no key) |
| 8 | Timers and alarms, durable | **LIVE-Pi** software; audible **PARTIAL** | B2-8a: due 0.46 s late, cue held ~42 s (G19). 1.3.9 acceptance: fired 0.32 s late after a restart. G19 idle-cue fix verified offline | **Audible cue at the due time not yet confirmed (G19)** |
| 9 | RGB LED and TM1637 display (GPIO BCM 17/27/22, 23/24) | **IMPL** + OFFLINE | B1-C04: route and receipt only; "no real LED changed". Backend `simulated` on the Pi (B2-8a addendum) | Physical output never verified; needs wiring + `swift configure --devices pi` |
| 10 | Thermostat / smart home | **OFFLINE** | Home Assistant MCP double (stdio and HTTP + bearer) | No real Home Assistant available → **N/A** unless an instance is provided |
| 11 | Music / media (Spotify) | **OFFLINE**; speaker volume and mute **LIVE-Pi** | B2-8b: volume and mute PASS (physical). Spotify double only | Live Spotify not verified (no linked account) |
| 12 | Web research with references | **LIVE-Pi** | B1-C06, B2-9: cited, publisher date | Latency: 13.9 s first audio against 4.5 s (G5, see 29). Candidate `8f4ffc7` saves 2.2–3.6 s on time-sensitive questions (LIVE-laptop) |
| 13 | Coding and artifact generation (site task: generate, test, repair) | **LIVE-Pi** | 2026-12-02: Kestrel-64 task completed in 4.7 s with 2/2 Chromium checks ([STATUS](STATUS.md) 1.3.10). 1.3.5 artifact with 4 checks + audit | A water-saving task failed its own checks; the repair did not converge (recorded, not a defect of the mechanism) |
| 14 | GitHub research (official MCP server reads) | **LIVE-Pi** (Baseline 2) + **LIVE-laptop** | Two unfamiliar repos compared; private repo read ([CAPABILITIES](CAPABILITIES.md)) | — |
| 15 | GitHub publishing and management (15 operations) | **LIVE-laptop** + OFFLINE | Disposable repo creation, pushes, issue, rename, release and approved deletion were verified. The published ME3 site was also read back. | **GitHub Pages live write remains unqualified.** The historical 403 shows a denied configuration request. The current credential passed a read-only gate requiring Pages and Administration write on `ai231`. A newly authorized in-scope test repository is needed. Fork, PR merge and workflow trigger were tested offline. |
| 16 | Durable background tasks, status, recovery | **LIVE-Pi** | SIGKILL mid-task resumed with no new spend; restart durability; 1.3.9: "continue" resumed an interrupted task | Status selection fix `8ff8dc2` in the candidate (OFFLINE + replay of the Pi jobs database), unreleased |
| 17 | Approval-controlled actions | **LIVE-Pi** + LIVE-laptop | Reject path: job cancelled, GET 404 (Baseline 2). Deletion waited for one approval (laptop) | — |
| 18 | General-purpose tool execution (agent over 8 tools + MCP) | **LIVE-laptop** | Frozen acceptance sets ([CAPABILITIES](CAPABILITIES.md)) | — |
| 19 | Persistent conversation, task and spend state | **LIVE-Pi** | Turns, tasks, spend and devices identical after restarting both services ([STATUS](STATUS.md) Baseline 2) | — |
| 20 | Phone calls / SMS | **N/A** | Declined by design; never verified in ME3 | — |

## 2. Platform, operations and security

| # | Requirement | Status | Evidence | Open point |
| --- | --- | --- | --- | --- |
| 21 | Standalone Pi operation, no laptop runtime | **LIVE-Pi** | All B1/B2, Corvane and 1.3.10 checks ran with the Pi alone (OpenRouter, Deepgram and Tavily from the Pi) | — |
| 22 | ARM64, 4 GB RAM budget | **LIVE-Pi** | Dashboard 441–454 MiB, worker 270 MiB with Chromium, 0 OOM. Ingest scope `MemoryMax=1536M`. Bench adapter peak 743 MiB of 2 GiB | — |
| 23 | Automatic startup on boot | **N/A by owner decision** | Boot start off; manual `swift start` is the permanent configuration (2026-12-02) | Documented deviation from brief §7/§8 |
| 24 | Recovery after crash or restart | **LIVE-Pi** | Worker kill and resume, restart durability, timer survives restart | — |
| 25 | Install, upgrade, rollback | **LIVE-Pi** | GitHub-tag `swift update` with SHA-256 check (1.3.9, 1.3.10 in 13 s). Rollback 1.1 s, matched snapshot | — |
| 26 | Security: authentication, TLS, secrets, untrusted code | **LIVE-Pi** + OFFLINE | `__Host-` cookie token, rotated 2026-12-02 (old → 401). HTTPS with own CA. Secret scan on every push. Generated code only in sandboxed Chromium | G17: TLS certificate is tied to the init-time address; a Wi-Fi change gives a name mismatch |
| 27 | Provider accounting and budget bounds | **LIVE-Pi** | Per-turn `cost_usd`, Tavily credits, benchmark ledger with `ME4_BENCH_BUDGET_USD` | — |
| 28 | Dashboard UX (upload progress, formats, health, tasks, artifacts, reload persistence) | **LIVE-Pi** | Authenticated browser ZIP intake (`16da5e5`). Desktop/mobile polish (`f7c3e6e`) | G23: Mute is speaker-only; the label is ambiguous |
| 29 | Performance parity (first audio ≤2.5 s direct, ≤4.5 s cited) | **FAIL** (targets); improved in the candidate | Stage times from 53 Pi turns: ASR finish 0.33–0.67 s, TTS first byte 0.55–0.91 s, router 0.9–2.0 s, document model 1.2–3.3 s, web 3.9–18.4 s, agent loop 2.6–16.9 s. First audio: direct 1.9–2.9 s, documents 3.4–5.3 s, web 7.3–20.7 s. Candidate `8f4ffc7`: −2.2–3.6 s on time-sensitive web questions (LIVE-laptop) ([STATUS](STATUS.md)) | Router call and unstreamed verified answers remain. First audio not re-measured on the Pi |

## 3. Original ME4 document objectives

| # | Requirement | Status | Evidence | Open point |
| --- | --- | --- | --- | --- |
| 30 | Unfamiliar documents | **LIVE-Pi** | Lumenford, 6 files (B2-1). Corvane mixed 12 files on 1.3.8, 0 failures. Marrowfen cold | — |
| 31 | Ingestion scalability | **PARTIAL** | Marrowfen 328 MB cold: full in 61.2 min, 0 OOM. Finance 2,942 pages in 29.3 min (< 55 min). Corvane done at 780 s | **The 1,553-file / 668 MiB `site-360` upload FAILED on Baseline 2 (no native evidence in 33 min) and was never re-run after the ingest rework** |
| 32 | Progressive answerability (5/10-minute gates) | **PARTIAL** | Marrowfen: 3 native answers at ~3 min, all 7 at ~10 min (processing basis; upload-inclusive gate missed by ~2 min). Corvane 1.3.8: 3/5 at 5 min | Blind discovery in long books within 10 min unverified |
| 33 | Grounding and verified citations | **LIVE-Pi** | Verifier: context phrases, OCR repair, false-acceptance controls refused (1.3.9). 1.3.10: 5/5 cited | Citation preservation is Codex's |
| 34 | Multimodal (scans, charts, photos, PPTX rasters) | **LIVE-Pi** | 1.3.10 permit OCR. Pump-house sign "7". C9 chart from pixels 3/3 (laptop, `ed9b5f5`) | Visual answers need `ME4_VISUAL_ANSWERS=1`; captions budget off |
| 35 | Exact table calculation | **LIVE-Pi** | North approved 1915; CSV Q4 2,730 with rows | — |
| 36 | Cross-document and combined document + web reasoning | **PARTIAL** | Doc–doc conflict: 1,284 vs 1,197 cited (Pi). Mixed research 10.2 s, both citations (Pi, 1.3.5). Combined-answer iterations 6/6b parked | Mixed artifact dropped one exact URL (laptop) |
| 37 | Research → report → publish chain, end to end | **PARTIAL** | Components LIVE; the whole chain never run live ([CAPABILITIES](CAPABILITIES.md) workflows) | One live run |
| 38 | Benchmark compliance (crb class-v1) | **READY, not run** | Adapter: 30/30 in the $0 mock smoke. Packs fetched and SHA-verified. `crb check` 8/9 (adapter not running) ([BENCHMARK](BENCHMARK.md)) | Judge key + approved budget (~$1.5 system + ~$1.9 judge) |

## 4. Genuine outstanding gaps and the minimum action for each

Ordered by impact on the submission.

1. **Official benchmark not run (38).** Set the judge key as instructed (owner-only file), approve the budget, then run one `crb run`. About 2–2.5 h, ~$3.4.
2. **Physical voice items (2, 4, 6, 8; G19–G21).** Run the prepared 15-minute [functional and class latency session](FINAL-ACCEPTANCE.md#3-physical-voice-session-one-sitting-about-15-minutes) with voice-log capture and a room recording. It covers:
   - the audible timer;
   - G20/G21;
   - barge-in timing on the Pipecat host;
   - acknowledgement and substantive first-audio latency on 1.3.11 (29).
3. **Large-corpus scalability (31): not mandatory.** Neither the class template nor the class benchmark sets an upload size; the benchmark needs each pack ingested within 60 min, and a 2,942-page pack took 29.3 min. The 668 MiB targets are our own Baseline 3 goals. Record the 2026-11-29 failure as historical and the qualified sizes as the claim ([FINAL-ACCEPTANCE](FINAL-ACCEPTANCE.md#large-upload-retest-668-mib-not-mandatory)).
4. **GitHub workflow (15) qualified on laptop.** The existing research-to-Pages run returned anonymous HTTP 200. The follow-up issue, release, status and scoped deletion passed the separate disposable-repository run. [Live evidence](STATUS.md#1311-candidate-task-reliability-and-live-github-workflow-2026-12-02-laptop).
5. **First-audio latency (29).** Measure substantive first audio in the voice session (2). The next largest delays are:
   - the router call on non-fast-path turns (0.9–2.0 s);
   - verified answers that are spoken only after verification ends.
6. **Release gate passed.** 1.3.11 is installed and qualified for the next session. `swift rollback` to 1.3.10 is available.
8. **ME3-parity gaps in autonomous task handling** (recorded 2026-11-29 live and 2026-12-02; the implementation is frozen, so these are listed, not fixed):
   - **GitHub failures lose GitHub's reason.** `GitHubClient.rest` raises "GitHub returned HTTP 403 for POST …" without GitHub's message or `x-accepted-github-permissions`. A permission failure was also labelled `retryable: true`, although it cannot succeed until the owner acts. Minimum fix: carry the message and accepted permissions into the error, and classify 401/403 permission failures as not retryable.
   - **Follow-up edit took three agent attempts.** "Also show Kelvin on that page" first tried to edit an unfinished site, then started a GitHub task that the scope check refused, then made a repository edit that waited for an approval the typed instruction should already have granted. The context part was fixed (`5e23e61`); the approval step for a typed, in-scope edit remains. Step 2c of the demonstration measures it.
   - **Site repair did not converge** on one generated page (the water-saving tips task failed its own checks after one repair). Recorded, with no fix.
   - Verified completion (readback after every write, anonymous fetch of the Pages URL) and recovery (resume after a worker kill, "continue" after an interruption) are at or above ME3 parity on existing evidence.
7. **Accepted as N/A or known limitation (record only, no action):**
   - boot startup (23, owner decision);
   - physical LED and display (9, unless wired);
   - Home Assistant (10) and Spotify (11), with no accounts;
   - phone and SMS (20);
   - G17 TLS address binding;
   - G22 corpus-name STT;
   - G23 mute label;
   - the unlogged `/api/turn` 502 seen once under ingest load.

## 5. Omissions found beyond the listed examples

- **Calendar and e-mail** (brief §3): not added, and no account was authorized → N/A.
- **Cloning repositories without executing them** (brief §4): enforced by design (reads through MCP, no execution tool). Only offline evidence.
- **Safe persistent-data migrations** (brief §8): exercised implicitly by 1.3.x updates that reuse existing indexes (Corvane index on 1.3.9). No dedicated migration test.
- **Visual-processing privacy** (brief §9): captions off by default, per-upload flag `X-ME4-Visual-Captions`. Dashboard wording not separately audited.
- **Wi-Fi rejoining a different network after reboot** (Baseline 2): unresolved, but environmental. It matters for any boot-time demo.
