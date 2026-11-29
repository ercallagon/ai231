# Pi acceptance of the framework release (one coordinated session; approval required)

This is the single on-device acceptance for the Baseline 2 release: Pipecat hands-free conversation, LangChain/LangGraph agent and durable tasks. It runs after the deployment approval and the install in [UPGRADE.md](UPGRADE.md) steps 1–3, and it replaces separate room, resource and document trials. Nothing here pushes to Git. GitHub publishing is tested only against a repository the owner names for the purpose, or skipped.

Label every number **historical Pi**, **Pi (this run)** or **laptop**. Only "Pi (this run)" numbers count. Record each step's PASS or FAIL with the time in `~/ai231/me4-voice-document-agent/var/runtime/acceptance/<REV>/results.jsonl` (one line per step, no transcripts of private speech, no credentials). Any FAIL in steps 1–4 stops the session and goes to rollback (UPGRADE.md step 4). A FAIL later is recorded and triaged, and it doesn't automatically mean rollback.

## Provider budget for the whole session

| Provider | Ceiling | Expected |
| --- | --- | --- |
| OpenRouter | $0.30 | ≈ $0.10: about 60 turns plus 2 site generations |
| Deepgram | $1.00 | ≈ $0.35: about 25 min of streamed ASR plus TTS |
| Tavily | 15 credits | ≈ 8 |

The dashboard's spend card is the running meter. Stop if a ceiling is reached.

## 0. Preconditions (read-only)

- The owner has installed and started Swift personally, following [SETUP.md](../../docs/SETUP.md) (fresh) or "Upgrading an existing installation" there. The agent does not install, configure or start Swift on the owner's behalf.
- `setup.py check` shows the release, the built environment, all credentials present and no unfinished tasks; `setup.py credentials` shows each configured key accepted.
- `sha256sum -c SHA256SUMS` passes in the release folder.
- **Nothing of Swift starts by itself.** After a reboot, before and after login:
  - `systemctl --user list-units --all 'me4*'` lists nothing active;
  - `ls ~/.config/systemd/user/default.target.wants/` has no `me4` entry;
  - `ps -eo args | grep -E 'me4_voice|me4-voice-document-agent/var'` shows no process.
  
  The 2026-11-29 cause was enabled Baseline 2 units started by the lingering user manager (HANDOVER, "Pi cleanup").
- Note the baseline with Swift stopped: `free -m`, `vcgencmd measure_temp`, `vcgencmd get_throttled`, the fan speed (`cat /sys/devices/platform/cooling_fan/hwmon/*/fan1_input`), and disk free.

## 1. Install and explicit start (pass/fail)

- `python3 swift.py setup` (or `python3 swift.py update`) finishes with "installed and stopped" and nothing in the `systemctl --user` log was enabled or started. The `swift` command (or `swift-me4` when another program has the name) is installed, and `python3 swift.py doctor` passes. Record:
  - the environment build time, offline from `wheels/`;
  - the qualification-test time and peak memory under `MemoryMax=1536M`;
  - whether an earlier boot start was removed.
- `python3 swift.py start` prints "Swift is ready" with the readiness line, which includes `voice: listening for Hey Swift` when the hands-free assets are configured. Record the time to ready and any part it names.
- `/api/status` then shows `lifecycle.state` = `ready`, documents ready, speech `asr` and `tts` ready, the answers model configured, the worker running, and spend and context durable.
- `journalctl --user -u me4-pi-lan -u me4-pi-lan-jobs --since <start>` has no traceback.
- **Pass:** all of the above.

## 1a. Lifecycle and resources (pass/fail)

Sample once per second with `setup.py status` (or `systemctl --user show -p MemoryCurrent,CPUUsageNSec`), `top -b -n1`, the temperature and the fan speed. Each state lasts 3 min unless noted.

| State | How | Gate |
| --- | --- | --- |
| Stopped (before) | `setup.py stop` | no process in a Swift cgroup; Swift CPU 0 |
| Initializing | `setup.py start` | record time to ready and peak CPU and memory |
| Ready, idle | `setup.py start --mode text` (or `disarmed`), nothing asked | dashboard ≤ 1.2 GiB, worker ≤ 900 MiB, Swift CPU ≤ 5% of one core, no import running |
| Ready, listening | `setup.py start` (hands-free, the default), **no browser open**, no speech | Swift CPU ≤ 15% of one core plus the echo canceller; "Hey Swift" answered with no dashboard |
| Active | 5 typed and spoken turns | record per-turn CPU, memory peak, temperature |
| Stopped again | `setup.py stop` | "no Swift unit or process remains" (no `pw-record` or `arecord`); microphone and speaker free (`arecord -D <device> -d 1 /dev/null` succeeds); temperature falls back towards the stopped baseline within 10 min |
| After a reboot | `sudo reboot`, then log in | `setup.py status` shows Swift inactive and boot start off; nothing listens on 8765 |

Then, only if the owner wants it: `setup.py boot on`, reboot, and Swift is ready without a login; `setup.py boot off` undoes it. Throughout, `vcgencmd get_throttled` must stay `0x0`.

Diagnosing the Baseline 2 load (197% CPU, 22.3% RAM, 65.3 °C, fan 6,432 RPM while running; 46.6 °C after stopping): confirmed on 2026-11-29 as the unfinished 1,553-file `site-360` import, which Baseline 2 resumed at every service start (one child at about 210% CPU, 71.4 °C; HANDOVER, "Pi cleanup"). The import was removed from the Pi; this step measures the clean release. If "Ready, idle" fails, record `top` per process and `systemd-cgls --user` before changing anything.

## 1b. Execution placement (pass/fail; laptop powered off or disconnected)

Confirms that the Pi owns the runtime and that nothing ordinary needs the laptop. Run it with the laptop off the LAN; a phone or another browser is the only client.
- **Processes.** `setup.py status` shows both services active. Their cgroups (`systemd-cgls --user`) hold the voice server (Pipecat, LangGraph/LangChain, speech MCP children) and the jobs worker. `me4-pi-client` is not installed.
- **Outbound connections.** During one document turn, one web turn and one upload, `ss -tnp` for the two services' PIDs shows only OpenRouter, Tavily and Deepgram (when voice is armed) plus GitHub for approved tasks. No connection goes to a LAN host other than the browser client.
- **Fresh state.** With `ME4_UPLOADS_DIR` set and no `documents.sqlite`, preflight reports "starts empty; upload a document ZIP" and the dashboard starts. A ZIP with no `.swift-index.sqlite` package becomes searchable from Pi-native extraction, OCR and BGE alone (`progressive_config` and `stage_seconds` in the upload record).
- **Pi-orchestrated cloud enrichment.** Only with `ME4_VISUAL_CAPTION_BUDGET_USD` set and the upload's visual box ticked: the import scope makes the caption requests, results land in `visual_caption_cache` in the Pi's index, and a repeat upload of the same ZIP makes zero caption calls.
- **Persistence.** After `setup.py restart`, the same corpus, conversation, tasks and spend are served without any laptop step.
- **Fail** if any ordinary turn, upload or restart needs a laptop service, a laptop-built index or a package.

## 2. Resource baseline

Covered by step 1a. Also record the framework import cost: process PSS after start minus the historical 159 MiB pre-framework dashboard RSS.

## 3. Physical audio: hands-free conversation on Pipecat

Use the real USB microphone and speaker through the echo-cancel nodes. Start with `setup.py start` and run the first five utterances with **no dashboard open** (the laptop off or disconnected); open a phone dashboard only to watch the rest. Also check: **Disarm Hey Swift** releases the microphone, **Arm Hey Swift** re-arms, and closing the phone tab keeps the Pi listening. One speaker at normal distance (1–2 m) and one ambient-noise condition (a radio or fan at conversational level). Run 12 utterances, mixing direct, document and follow-up questions.

| Measure | Gate |
| --- | --- |
| Wake detection on "Hey Swift" | ≥ 9 of 10 attempts; 0 false wakes in 5 min of ambient TV or radio |
| Session behaviour | follow-ups without the wake phrase; "goodbye" and 60 s of silence each end the session |
| Speech end to final transcript (p50 / max) | ≤ 0.8 s / ≤ 1.5 s (laptop live: 0.51 s median) |
| Speech end to first reply audio, direct answers (p50) | ≤ 2.5 s |
| Speech end to first reply audio, cited document answers (p50) | ≤ 4.5 s (historical Pi push-to-talk: 4.32 s after Stop) |
| Barge-in during the reply, 10 attempts including 3 in a row | speaker silent ≤ 400 ms from speech onset; 0 stale audio afterwards; the interrupted question kept as context |
| False barge-ins during 5 full replies without user speech | 0 |
| "Stop" during a reply | silence, no model call |
| A task started by voice, then a barge-in | the task keeps running (visible in Tasks) |
| Word errors on the 12 scripted utterances | ≤ 10% |

The dashboard bubble fills with interim transcription live, and every turn's `pi_handsfree` events and timings are in the voice log. No acknowledgement phrase is spoken. **Pass:** every gate met. A miss on one latency gate is recorded with the provider's first-byte time before any retune; thresholds are not changed during the session.

## 4. Integrated agent workflows

Follow [UPGRADE.md](UPGRADE.md) step 6 (the demo acceptance), with these additions for the framework release:

- **Multi-step agent route.** "Compare <document figure> with <current public figure> and tell me the difference." The turn shows document search, web research and calculate, with one document and one dated web citation.
- **Read-only GitHub through the official MCP server**, when the GitHub credential is configured. "What are the latest commits in my <repo> repository?" Commits are listed and nothing is written.
- **Durable task across a worker kill.** Start a local site build. Run `systemctl --user kill -s SIGKILL me4-pi-lan-jobs` right after "generated" appears in its events, then wait for the restart. The generation is reused with no new model call. The task reaches "awaiting approval" or "interrupted" (then Retry), and is never repeated silently.
- **Approval binding.** Reject one plan, and nothing is written. Approve one only against a repository named for the test, or skip publishing.
- **Restart durability.** `setup.py restart`. Conversation context, tasks, spend and device state are all still present.

**Pass:** UPGRADE.md step 6's pass rule, plus all additions that apply.

## 5. Large-corpus document targets (outstanding from the scale qualification)

Native FTS5 at 888 MiB was qualified on the laptop only. Full OCR and BGE enrichment at that size, behaviour under concurrent load, and cold-disk performance remain open (`scratch/document-scale/report.md`). Use the frozen synthetic tiers (`fixture.py 72` and `fixture.py 360`), copied as ZIPs. They contain no private documents.

| Measure, 190 MiB tier and then the ≈ 0.9 GiB tier | Gate |
| --- | --- |
| Browser upload to the first verified cited answer | ≤ 3 min (historical Pi, 190 MiB: 1.81 s after ingest start) |
| Machine-readable coverage, native plus OCR | ≥ 95% of pages within 15 min of ingest start (0.9 GiB) |
| Complete OCR and BGE readiness | recorded, no gate (laptop projection ≈ 30 min serial; the Pi is expected to be slower) |
| Dashboard peak memory during ingest | ≤ 1.2 GiB; no OOM kill |
| A restart during enrichment | the import shows "paused"; **Resume** continues from its checkpoints; finished work kept |
| Matched questions answered with a verified citation (the frozen set) | ≥ the laptop's OCR + BGE recall at 6 (19/22) |

## 6. Combined load

While the 0.9 GiB tier is enriching, hold a 5-minute hands-free conversation of about 8 turns, including 2 barge-ins, and run one local site build with its Chromium checks.

- **Gates:**
  - every step 3 gate holds, with latency gates relaxed by +0.5 s;
  - no service restart or OOM;
  - dashboard ≤ 1.5 GiB and worker ≤ 1.5 GiB (MemoryMax);
  - dashboard loop lag p99 ≤ 20 ms (from the voice log timings).

## 7. Rollback rehearsal (optional; needs its own approval)

- **Rollback.** Run `setup.py rollback --start`. The previous configuration, units and databases return, including the checkpoints, and the restored services are healthy. No boot start is enabled.
- **Reinstall.** Reinstall the release. Nothing changes unexpectedly, and the acceptance data from steps 3–6 is the only difference.
- This rehearses the real path back to the state the Pi ran before the install.

## Result

**Accepted** when steps 1, 1a, 1b and 2–4 pass and steps 5–6 meet their gates or have each miss recorded with its measured cause. Then update `docs/STATUS.md` with the "Pi (this run)" table and mark the release deployed.
