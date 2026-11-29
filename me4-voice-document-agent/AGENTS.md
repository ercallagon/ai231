# Swift ME4: guide for coding agents

Start here. This file and the documents it links are the whole handover, so no earlier conversation is needed. Read [docs/HANDOVER.md](docs/HANDOVER.md) for what to do next, then [docs/STATUS.md](docs/STATUS.md) and [docs/DECISIONS.md](docs/DECISIONS.md) before changing anything. The repository-wide rules in [../AGENTS.md](../AGENTS.md) also apply.

## What this is

Swift is a voice and document assistant that runs entirely on a Raspberry Pi 5. The Pi is a shared device, so Swift runs only when the owner starts it: stopped after boot, never enabled or started by an install, released completely by `setup.py stop`, and started at boot only after `setup.py boot on`. With the hands-free assets configured, a start listens for "Hey Swift" with no browser open (`--mode disarmed` or `text` to opt out). Two user services, grouped by `me4.target`, run on the Pi:
- `me4-pi-lan`: the HTTPS dashboard, the Pipecat voice host, the turn router and the LangChain agent;
- `me4-pi-lan-jobs`: LangGraph durable tasks over a SQLite queue.

Documents, indexes and task state stay on the Pi. Cloud calls go to OpenRouter (Gemini 3.1 Flash Lite), Deepgram (speech, through Swift's own speech MCP servers), Tavily and GitHub (the official GitHub MCP server).

**The objective:** cited answers from an unfamiliar document set, natural full-duplex voice, web research, device actions, and one-instruction app building and GitHub management. All of it must be qualified on the Pi and in the class RAG benchmark.

Module map: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Capabilities and the tool catalog: [docs/CAPABILITIES.md](docs/CAPABILITIES.md).

## Where things are

| Need | Look in |
| --- | --- |
| Next steps, acceptance gates, release values | [docs/HANDOVER.md](docs/HANDOVER.md) |
| Everything done so far, by stage and commit; rejected alternatives | [docs/HISTORY.md](docs/HISTORY.md) |
| Decisions and their evidence | [docs/DECISIONS.md](docs/DECISIONS.md) |
| Dated measurements (running log, newest first) | [docs/STATUS.md](docs/STATUS.md) |
| Class benchmark: Rounds 1–5, SOTA screen, official-run commands and costs | [docs/BENCHMARK.md](docs/BENCHMARK.md) |
| Install, operation, surprise-document test | [docs/SETUP.md](docs/SETUP.md), [deploy/pi/UPGRADE.md](deploy/pi/UPGRADE.md), [deploy/pi/ACCEPTANCE.md](deploy/pi/ACCEPTANCE.md) |
| Curated, labelled numbers (JSON and CSV) | [docs/evidence/](docs/evidence/) |
| Measurement scripts | [experiments/](experiments/) |
| Licensing review (no licence assigned) | [docs/LICENSING.md](docs/LICENSING.md) |
| Raw local evidence (owner's laptop only, ignored) | `scratch/EVIDENCE-MANIFEST.md`, `~/benchmarks/` |

## Do not repeat

These are settled. Each has its evidence in HISTORY and DECISIONS. Reopen one only for a newly demonstrated failure.
- **Framework choice.** Pipecat for voice, LangChain `create_agent` and LangGraph for the agent and tasks. Onit, a hand-written loop, Deep Agents and DBOS were rejected.
- **Retrieval stack.** FTS5 + BGE-small with convex fusion, selective OCR, and exact table plans.
  - Rejected: rerankers, other embedders, ColBERT and ColPali, managed stores, DuckDB.
  - Rejected: more evidence pages for the benchmark, and a stronger generator, which was not needed.
- **Selective GitHub MCP reads** against the whole catalog.
- **The router plus verified pipelines** against an agent-only design.
- **The spoken acknowledgement** (removed; batch 1's 12 s waits on web and task turns reopen it only in the bounded F2b form in HANDOVER's backlog item 2), Smart Turn (deferred) and incremental LLM→TTS (not promoted).

## Working principles

- ME4 extends ME3. Reuse validated functionality and fix demonstrated weaknesses.
- Maximize verified progress per token and tool call. Inspect relevant code only, reuse evidence, run focused tests, and stop when the objective is met.
- Avoid repeated audits, speculative improvements, and unnecessary deployment cycles.
- **Feature freeze.** Fix only defects that a gate demonstrates. Prefer simple, mature components. Replace one only after a focused comparison on the same workload.
- **One objective per run**, with pass or fail criteria. Start with focused tests and real smoke checks; run the full suite at milestones.
- **Fail fast.** On a provider, authentication, quota or architecture blocker, record it, stop retrying, and resolve it or switch.
- **Label every number:** `pi`, `pi_replay`, `live`, `offline`, mock or `official_benchmark`. Never present mock or projected results as measured. Never call ME4 physically qualified, or Pi 4 supported, without that hardware run.
- **Record** results in STATUS, decisions in DECISIONS, curated numbers in `docs/evidence/`. Keep scratch work under the ignored `scratch/`.

## Authorization and budget

- **The owner installs, configures and starts Swift on the Pi personally.** An agent may stage a release and run the read-only `check` and `credentials`, then pauses until the owner confirms that setup and startup are complete.
- **The owner must approve:**
  - Pi contact, SSH and deployment, only after the owner confirms the Pi is reachable;
  - paid inference;
  - the official benchmark;
  - GitHub writes other than the owner's named test repository;
  - pushes;
  - sending confidential documents to a provider.
- **Spend.** Every OpenRouter call goes through one cumulative ledger (`ME4_BENCH_LEDGER`, with `ME4_BENCH_BUDGET_USD` as the cumulative ceiling), never reset per experiment. Bound retries and runtime.
- **Secrets.** Never print, commit, log or source credentials. Inspect key names only. Laptop keys are in `configs/*.local.env` (mode 600, ignored); Pi keys are in `~/.config/me4-voice/credentials/`.
- **Git.** The repository is public: scan a push range for secrets and private details first. Never force-push or rewrite history. `../me3-voice-agent/` is graded and read-only.

## Release workflow (GitHub-first)

1. Commit on a branch, run the focused tests and then the full suite, and push.
2. Tag the release commit `me4-capability-rc-<12-character rev>`.
3. Build the bundle twice and from a fresh sparse clone. All three must have the same SHA-256; record it.
   ```bash
   python3 -I deploy/pi/build_release.py bundle <rev> OUT --code-only <deployed rev>
   ```
4. On the Pi, follow UPGRADE.md step 1 ("From GitHub"): it fetches the tag, rebuilds, and checks that SHA-256. Then `setup.py check` and `setup.py credentials` (both read-only). The owner runs `setup.py install` (gated; Swift stays stopped) and `setup.py start`; `setup.py rollback` undoes an install.

**Current:** Swift 1.3.1, tag `me4-capability-rc-3ca82a135356`, code-only bundle SHA-256 `15c54a031f3d9d71a0b9b2a2af36b85eb1413a801a79a4fcb4393cbfa35f1ad6` (full `e97f66a43cff578f5965bf37ac886069f439e2982069b65400e7de2547228818`): published and running on the Pi (2026-11-29).

A code-only bundle refuses if any requirements file changed since the deployed revision. A first install, or new wheels, needs the full bundle (about 252 MiB, built on a Linux computer).

## Commands

```bash
# Tests (from me4-voice-document-agent/; no provider calls, a socket guard blocks non-loopback traffic)
python3.13 -m venv .venv && .venv/bin/python -m pip install -r requirements-test.txt
PYTHONPATH=src .venv/bin/python -m pytest -q                                   # full suite
PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_github_task.py         # one area
PYTHONPATH=src .venv/bin/python -m pytest -q $(sed 's/#.*//' deploy/pi/qualification-tests.txt | awk 'NF{print "tests/"$1".py"}')   # the Pi gate set
```

Optional assets enable more tests: `ME4_TEST_GITHUB_MCP`, `ME4_TEST_CHROMIUM`, `ME4_TEST_TESSDATA`, `ME4_TEST_PI_ASSETS`, and the wake and AEC variables (SETUP.md). The official benchmark commands are in BENCHMARK.md, "Pi setup, preflight and smoke", and need authorization.

## Known limitations and what is unverified

- **Pi live acceptance, batch 1 (2026-11-29, 1.2.0):** 3 PASS, 6 PARTIAL, 1 software-only PASS, 0 FAIL ([docs/evidence/pi-live-batch1.json](docs/evidence/pi-live-batch1.json); gap register G1-G17 and the backlog in HANDOVER). Verified on the Pi: wake, follow-up context, barge-in (physically), local actions, background site task and status, a cited document answer and an abstention.
- **Pi live acceptance, batch 2 (2026-11-29, 1.3.1):** 3 PASS, 5 PARTIAL, 1 FAIL ([docs/evidence/pi-live-batch2.json](docs/evidence/pi-live-batch2.json); gaps G18-G24 in HANDOVER). A chart answer gave a wrong figure with a citation (G18, release-blocking). Verified: a small unfamiliar ZIP from the owner, exact fact and table figure, abstention, barge-in, volume and mute, spoken acknowledgements.
- **Still not qualified on the Pi:** wake rate and false wakes, WER, lifecycle resource gates, laptop-independent operation, the 1,553-file archive ingest (failed on Baseline 2; fixed on the laptop only), visual answers (failed in batch 2), publishing, physical LED and display, Spotify, Home Assistant, and the class benchmark.
- **Not verified live:**
  - GitHub Pages enablement (the token lacks `pages=write`);
  - merged pull requests;
  - voice-originated GitHub tasks;
  - collaborator repositories;
  - Home Assistant, Spotify, and the GPIO LED and display.
- **Not run:** the official class benchmark, and anything on a Raspberry Pi 4.
- **Open document weaknesses** (Round 5): cross-document contradictions and some chart questions come back partial or missing.
- **Design limits:** calls and SMS are declined. GitHub writes beyond issues, comments, pull requests and forks stay on the connected account.

## Pi installation contract

Every Swift file on the Pi lives in `~/ai231/me4-voice-document-agent` (`var/runtime`, `var/config`, `var/data`, `var/log`); never install elsewhere and never use `scratch/` for production data. There is one first-time procedure and one update procedure, documented in README.md and docs/SETUP.md; keep them identical and do not add others:

- First installation: `mkdir -p ~/ai231/me4-voice-document-agent && cd ~/ai231/me4-voice-document-agent`, download `deploy/pi/swift.py` from `main` as `swift`, `chmod +x swift && ./swift setup`.
- Update: `swift update`. Keys and integrations: `swift configure`. Lifecycle: `swift start|stop|status|restart|rollback|doctor`.
- Setup and update run preflight only, never the regression suite; they never start Swift (except restarting one that was running) or enable it at boot.
- A release is published by tagging `me4-capability-rc-<rev>` and committing `deploy/pi/release.json` (version, tag, commit, code-only and full bundle SHA-256) to `main`. Agents stage with `swift update --download-only` and leave installing and starting to the owner.

