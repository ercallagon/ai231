# Handover: from the laptop-qualified release to Pi qualification and grading

Current as of 2026-11-29. The feature freeze is in effect: change code only to fix a defect a gate demonstrates. What was done before is in [HISTORY.md](HISTORY.md); this file is what to do next. The Baseline 3+ handover that this file replaces is in Git history (`git show e1bff4cbf355:me4-voice-document-agent/docs/HANDOVER.md`).

## Current state

| Item | Value |
| --- | --- |
| Source of truth | `main` of `https://github.com/ercallagon/ai231`, folder `me4-voice-document-agent/` |
| Deployable release | tag `me4-capability-rc-5e23e6106d7a` → commit `5e23e6106d7a5f1c579e7d2cd77ff0941aab39b7` |
| Bundle | `swift-me4-5e23e6106d7a-aarch64.tar.gz`, code only on top of `57e7ecf065f2` (requirements unchanged), 0.7 MiB |
| Bundle SHA-256 | `d6f551f72fa9d788c243596bfddb4c9738f4760224a826fc88108f4c65b3d76b`; reproducible, so building from the tag must give exactly this |
| On the Pi | Baseline 2, `57e7ecf065f2`, last seen healthy 2026-11-27. The Pi was unreachable on 2026-11-28 and 29 and has not been contacted since. |
| Laptop qualification of the release | full suite 431 passed, 1 skipped, 0 non-loopback connections. Without optional assets: 389 passed, 43 skipped, 0 failed. |
| Provider spend so far | OpenRouter $0.349264 cumulative (ledger `~/benchmarks/spend/openrouter-ledger.jsonl`, local); Tavily and Deepgram within earlier ceilings |
| Licence | unassigned, pending the owner's review ([LICENSING.md](LICENSING.md); PyMuPDF is AGPL) |

Commits on `main` after the release tag change only documentation. The bundle ships `src`, `tests`, `deploy` and the requirement files, not `docs/`, so the tag remains the deployable reference.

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

Each gate has a procedure in [../deploy/pi/ACCEPTANCE.md](../deploy/pi/ACCEPTANCE.md) or [../deploy/pi/UPGRADE.md](../deploy/pi/UPGRADE.md). Its session budget is OpenRouter $0.30, Deepgram $1.00 and Tavily 15 credits, which the owner must approve. Any FAIL in gates 1–4 means rollback (`setup.py rollback`) and triage.

1. **Pi connectivity.** The owner confirms the Pi is on the LAN. Then reach it with the SSH alias the owner provides; never sweep the network without permission. Record `hostname`, `uname -m`, `python3 --version`, `free -m`, `vcgencmd measure_temp`, and `systemctl --user status me4-pi-lan me4-pi-lan-jobs` (expected: Baseline 2 healthy).
2. **Deploy the exact release from GitHub** (UPGRADE.md step 1, "From GitHub"), with:
   ```bash
   TAG=me4-capability-rc-5e23e6106d7a; DEPLOYED=57e7ecf065f2
   EXPECT=d6f551f72fa9d788c243596bfddb4c9738f4760224a826fc88108f4c65b3d76b
   ```
   Then run `python3 ~/swift-me4/releases/5e23e6106d7a/deploy/pi/setup.py check`. It must report the existing environment as reusable and every credential present. Then run `setup.py install`. It gates on preflight and the ARM64 qualification tests under `MemoryMax=1536M`, backs up, switches, checks health within 60 s, and rolls back by itself on failure.
3. **Environment and credentials** (ACCEPTANCE step 0 and 1).
   - `/api/status` within 60 s shows documents, ASR and TTS ready, the model configured, the worker running, and spend and context durable.
   - The journal has no traceback.
   - Required credentials: OpenRouter and Deepgram. Optional: Tavily, GitHub, Spotify (`spotify_auth.py`, a one-time sign-in), and Home Assistant (`mcp-services.json`).
4. **Automatic startup and laptop-independent operation** (ACCEPTANCE steps 1 and 1a).
   - A cold reboot brings both services up without a login.
   - With the laptop off, a phone runs one document turn, one web turn and one upload. `ss -tnp` shows only provider hosts.
   - A restart keeps the corpus, conversation, tasks and spend.
5. **Dashboard and an unfamiliar document set** ([SETUP.md](SETUP.md#testing-with-an-unfamiliar-surprise-document-set)).
   - A fresh ZIP that was never indexed is uploaded from a phone browser.
   - Targets: inventory ≤ 60 s, first cited native answer ≤ 3 min, 95% native coverage ≤ 15 min. Record OCR and BGE throughput.
   - Questions cover a fact and a follow-up, an exact table figure, two documents, an absent fact (it must abstain), and a mixed documents-and-web question.
6. **Large-archive ARM64 ingestion and resources** (ACCEPTANCE steps 5 and 6).
   - Use the 668 MiB, 1,553-file `site-360` archive already on the Pi. Baseline 2 failed here; Baseline 3's fixes are untested on the Pi.
   - Gates: first cited answer ≤ 3 min, ≥ 95% coverage in 15 min, dashboard ≤ 1.2 GiB and no OOM, restart resumes.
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
    - If a fix was needed, tag a successor (`me4-capability-rc-<12-char rev>`), build it reproducibly, record its SHA-256, and redeploy through gate 2.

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
| Verified on the Pi (`pi`) | Baseline 2: boot 8 s, memory, SIGKILL resume, rollback 1.1 s, unfamiliar 7-file ZIP, push-to-talk 4.32 s; room barge-in 0.5–0.7 s (`c0ffee8`) | STATUS, evidence/results.json |
| Pi recordings replayed (`pi_replay`) | ERLE 36.8 / 34.8 dB; 0 false interruptions | STATUS |
| Live on the laptop (`live`) | Rounds 3–5 acceptance; router A/B; GitHub lifecycle on a disposable repository | BENCHMARK, evidence/live-github-qualification.json |
| Offline, doubles or official binary (`offline`) | the suites; Home Assistant and Spotify doubles; MCP tool-schema sizes; `setup.py init` sandbox | tests/, evidence/mcp-tool-selection.json |
| Projected, not measured | Pi ingest time for class packs (HR about 23 min, CS about 32 min); official-run cost | BENCHMARK |
| Blocked by permissions | GitHub Pages (token lacks `pages=write`) | evidence/live-github-qualification.json |
| Deferred to hardware | every gate above for this release; physical voice; GPIO; Pi 4 | this file |

## Appendix: selective visual captions (optional, off by default)

Cloud captioning sends selected original images (full-page rasters, sparse vector figures, picture slides and photos) to OpenRouter's Gemini 3.1 Flash Lite, with zero data retention, data collection denied and a price cap. Enable it only for documents approved for cloud processing.

1. Add to `~/.config/me4-voice/pi-lan.env`; `setup.py` keeps existing settings across installs:
   ```
   ME4_VISUAL_ANSWERS=1                  # answer visual questions from the original pixels
   ME4_VISUAL_CAPTION_BUDGET_USD=0.10    # per-ZIP caption ceiling; unset or below 0.005 disables captions
   ```
2. Run `systemctl --user restart me4-pi-lan`. The upload panel then offers "Make diagrams searchable with cloud vision … up to $0.10 per ZIP".
3. Tick the box per upload. Without the tick, or without the budget, ingestion is purely Pi-native.
4. Captions are cached by model, prompt recipe, content digest and locator, so a re-upload makes zero caption calls. The upload record shows `visual.state`, `provider_calls`, `billed_usd` and `uncertain_requests`.

Laptop cost reference: 8 images cost $0.0052; a two-page ZIP cost $0.0014.
