# Final release and acceptance procedure

The candidate on `main` is frozen. It contains the commits accepted after 1.3.10: `8ff8dc2`, `31f5781` (Codex `70c9ee0`) and `8f4ffc7`, plus documentation. Installed 1.3.10 stays the fallback until every step below passes.

Run the steps in this order. Each one names its pass criterion; stop at the first failure and use `swift rollback`. The current state of every requirement is in [READINESS.md](READINESS.md).

| Step | What | Cost | Time |
| --- | --- | --- | --- |
| 0 | Owner prerequisites: GitHub Pages permission, judge key, budget | — | 5 min |
| 1 | Release 1.3.11 and install it on the Pi | $0 | 15 min |
| 2 | Research → artifact → publish demonstration | ≈ $0.03 + 2–4 Tavily credits | 10 min |
| 3 | Physical voice session | ≈ $0.05 | 15 min |
| 4 | Official class benchmark | system ≤ approved ceiling (projected $1.3–2.0); judge ≈ $1.90 on the class key | 2–2.5 h |

## 0. Owner prerequisites

### GitHub Pages: one permission (cause verified 2026-12-02)

The 2026-11-29 site publish failed at `POST /repos/{owner}/{repo}/pages`. A no-op probe on 2026-12-02 used the same Swift token and the same call ME3 used. Its target was a repository that already had Pages, with its existing source, so nothing changed. GitHub's reply:

```
403 Resource not accessible by personal access token
x-accepted-github-permissions: pages=write,administration=write
```

**What the token has and lacks**
- `GET .../pages` answers 200 with `pages=read`, so Pages is granted read-only.
- Administration write is already granted: Swift renamed and deleted repositories live.
- The single missing permission is **Pages: Read and write**.
- Contents read/write, which the token has, does not cover enabling Pages. ME3's successful publish means its token carried Pages write.

**Steps**
1. Open GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens. Choose the token Swift uses; it expires 2027-01-30.
2. Choose **Edit** and set Repository permissions → **Pages** to **Read and write**. Change nothing else and keep the repository access as it is. Choose **Update**.
3. Do not regenerate the token. Editing permissions keeps its value, so neither `var/config/credentials/github.env` on the Pi nor the laptop file changes.
4. Publish only public repositories. GitHub Pages on a private repository also needs a paid plan.

**Laptop credential file (done 2026-12-02).** `configs/github.local.env` named its token `ME4_GITHUB_API_KEY`, but Swift reads `ME4_GITHUB_TOKEN`. The name was changed in place and the value was never printed. The file stays `chmod 600` and Git-ignored. Swift's own loader (`github.read_token`) now finds it: fine-grained, valid, expiry 2027-01-30.

### Benchmark judge key and budget

Store the teaching team's judge key on the Pi without it appearing on screen, in shell history or in any Swift configuration:

```bash
ssh swift-pi
umask 077; mkdir -p ~/.config/crb
read -rsp "CRB judge key: " K; echo; printf 'CRB_JUDGE_KEY=%s\n' "$K" > ~/.config/crb/judge.env; unset K
chmod 600 ~/.config/crb/judge.env; grep -c '^CRB_JUDGE_KEY=.' ~/.config/crb/judge.env   # prints 1
```

Approve a system ceiling for step 4. The recommendation is **$3.00**: the projection is $1.3–2.0, and the ceiling is a hard stop, not a target. OpenRouter credit was $10.06 on 2026-12-02.

## 1. Release 1.3.11

Follow the GitHub-first workflow ([UPGRADE.md](../deploy/pi/UPGRADE.md#publishing-a-release-for-swift-update)). Requirements are unchanged, so the release is code-only on `2dcc543e5eb3`.

1. Set `VERSION = "1.3.11"` in `deploy/pi/swift.py` and commit it as "Swift 1.3.11". That commit is `REV`.
2. Build the bundle twice and confirm the SHA-256 values are identical:
   ```bash
   python3 -I deploy/pi/build_release.py bundle REV OUT --code-only 2dcc543e5eb3
   ```
3. Scan `origin/main..REV` for secrets.
4. Tag `me4-capability-rc-<REV12>` and push `main` and the tag. Never force-push.
5. Rebuild from a fresh GitHub clone and compare the SHA-256 with step 2.
6. Commit `deploy/pi/release.json` (version, tag, 40-hex commit, `code_only_on`, `code_sha256`, `full_sha256`) and push it.
7. On the Pi, install, redacting the dashboard token that `swift update` prints:
   ```bash
   ssh swift-pi 'bash -lc "swift update"' | sed -E 's/(token[^A-Za-z0-9]*)[A-Za-z0-9_-]{16,}/\1<redacted>/I'
   ```
   It passes when the output says "downloaded and verified", `swift status` is running and healthy, and the dashboard is ready.
8. Do not enable boot start; startup stays manual by owner decision.
9. **Rollback:** `swift rollback` returns to 1.3.10.

## 2. Research → artifact → publish (disposable repository)

This demonstration covers composed workflow 1 in [CAPABILITIES.md](CAPABILITIES.md), which has never been run live end to end. It also covers Pages publication, repository writes and readback, follow-up context, approval efficiency and verified completion.

**Why it is typed:** a signed-in typed dashboard instruction authorizes its own ordinary steps; spoken requests wait for one approval. Replace `MMDD` with the date.

| # | Type in the dashboard | Pass criterion |
| --- | --- | --- |
| 2a | `Research the current official prices of the Raspberry Pi 5 models, then build a one-page website that lists them with their sources, test it, and publish it with GitHub Pages in a new public repository named swift-me4-demo-MMDD.` | See the list below. |
| 2b | `How is my website task going?` | Names this task first, as completed, with its Pages URL (`8ff8dc2`). |
| 2c | `In that repository, open an issue "Add a price history chart" and publish release v1.0.0.` | Completes with no approval. Issue #1 is open and v1.0.0 is the latest release, both read back. |
| 2d | `Delete the repository swift-me4-demo-MMDD.` | Waits for exactly one approval (deletion is sensitive). After approval, GitHub answers 404. |

Step 2a passes when all of these hold:
- one task completes with no approval prompt;
- the page shows only figures that web research verified, with their source URLs;
- the Chromium checks pass;
- the repository is public;
- the Pages URL fetched anonymously returns 200 and contains the figures;
- Swift reports the URL.

**Record for each step:**
- job steps and attempts (`jobs.sqlite`: `jobs`, `job_steps`);
- the number of approvals requested;
- the time from instruction to verified completion;
- cost.

These are the ME3-parity measures: autonomous handling, approval efficiency, reliable execution and verified completion.

If 2a fails after the permission change, GitHub's own message is still not in Swift's error, which keeps only the HTTP status. Read it with the read-only check in [READINESS.md](READINESS.md) §4 before retrying.

## 3. Physical voice session (one sitting, about 15 minutes)

**Setup**
- The voice uses the current document set, the small 5-file upload, and hands-free mode.
- Start the capture on the laptop first:

```
! ssh swift-pi 'tail -n0 -f ~/ai231/me4-voice-document-agent/var/log/voice-turns.jsonl' > ~/ai231/me4-voice-document-agent/scratch/voice-session-final.jsonl
```

Also record the room with a phone voice memo. The voice log measures barge-in from detection to speaker stop (0–9 ms recorded), not from your speech onset. The recording gives onset → audible stop, as in the 2026-11-24 room trial (0.5–0.7 s).

**Part A: functional**

| # | Say | Checks | Pass if |
| --- | --- | --- | --- |
| A1 | "Hey Swift" … "Who approved the Corvane discharge permit?" | wake word, document answer | wake chime; "Inspector R. Okafor" |
| A2 | (no wake word) "And on what date?" | follow-up | "3 June 2026" in the same session |
| A3 | "Hey Swift, tell me a long story about lighthouses." Interrupt after 3 s: "Stop. Who chaired the board meeting in March?" | barge-in, recovery | speech stops at once, no leftover audio; "Talia Mbeki" |
| A4 | Wait about 70 s (session closes), then "Hey Swift, what number is on the pump house sign?" | repeated wake word | wakes again; "7" |
| A5 | "Hey Swift, set a timer for twenty seconds." Then stay silent. | audible timer (G19) | confirmation; chime at about 20 s, not deferred |
| A6 | "Hey Swift, what's the latest news about the Raspberry Pi 5?" | cited web answer with the overlapped search | answer with a source; note first-audio time |
| A7 | "Hey Swift, set the volume to 50 percent." Then "Goodbye." | device control, session end | volume reads back about 0.50; session closes |

**Part B: class latency set** (machine-exercise method: N phrases × M runs on the Pi's clock)

Say each phrase 3 times, after "Hey Swift". Pause until each answer finishes.
1. "What's two plus two?"
2. "What's the capital of Australia?"
3. "How many crews are allocated to the North district?"
4. "Who chaired the Corvane board meeting in March?"
5. "What time is it?"

Write the five phrases to `scratch/voice-session-phrases.txt`, one per line. Then produce the table (mean and p95 of E2E, ASR final, answer ready, TTS TTFB, barge-in stop, plus WER):

```bash
python3 -I experiments/voice_latency_report.py scratch/voice-session-final.jsonl \
  --script scratch/voice-session-phrases.txt --out scratch/voice-session-report.json
```

LLM time to first token is not logged per voice turn. The report gives "answer ready" (transcript → full answer) instead; say so in the template.

## 4. Official class benchmark

Prerequisites:
- 1.3.11 is installed;
- the packs are verified ([BENCHMARK.md](BENCHMARK.md#official-dataset-readiness-on-the-pi-2026-12-02-verified-0));
- the judge key file exists;
- the ceiling is approved.

Stop the production services for the run with `swift stop`, so the adapter has the memory.

```bash
ssh swift-pi
swift stop
E=~/ai231/me4-voice-document-agent/var/config/pi-lan.env
PY=$(sed -n 's/^ME4_PYTHON=//p' $E); BGE=$(sed -n 's/^ME4_BGE_MODEL=//p' $E)
TESS=$(sed -n 's/^ME4_TESSDATA=//p' $E); SRC=$(sed -n 's/^PYTHONPATH=//p' $E)
RUN=%h/bench-official                       # fresh state and ledger: earlier smoke spend must not count
systemctl --user reset-failed swift-bench 2>/dev/null
systemd-run --user --unit swift-bench -p MemoryMax=2G -p EnvironmentFile=$E \
  -p EnvironmentFile=$(dirname $E)/credentials/openrouter.env \
  -E PYTHONPATH=$SRC -E ME4_OPENROUTER_BASE=http://127.0.0.1:8790/v1 \
  -E ME4_BENCH_BUDGET_USD=3.00 -E ME4_BENCH_LEDGER=$RUN/openrouter-ledger.jsonl \
  $PY -m me4_voice.bench_adapter --state $RUN --tessdata $TESS --bge-model $BGE
curl -s http://127.0.0.1:8000/health
cd ~/benchmarks/me4-rag-bench && . .venv/bin/activate
set -a; . ~/.config/crb/judge.env; set +a   # the key lives only in this shell's environment
crb check && crb run                        # default --official; never --full
```

### Budget enforcement

The adapter re-reads the ledger before every answer. It admits a model call only while spent + $0.005 reserve ≤ `ME4_BENCH_BUDGET_USD` (`bench_adapter.Ledger`), so no call can cross the ceiling. At the ceiling, answers become "I don't know" (`budget_reached`) and the run continues to completion; those answers score as wrong. So set the ceiling with margin, never at the projection.

Two cost sources sit outside that ceiling:
- `proxy.jsonl` is crb's independent cost record. It must equal the ledger.
- Judge spend is on the class key, not on the adapter ledger.

### Recovery and resume

| Failure | Action | Result |
| --- | --- | --- |
| `crb` stopped (Ctrl-C, SSH drop, crash) | `crb run --resume runs/<student>/<time>` | Completed ingests and answered questions are skipped (crb `runner._ingest`, `answers.jsonl`) |
| Adapter died | `systemctl --user reset-failed swift-bench`, then the same `systemd-run` with the same `$RUN`; then `crb run --resume …` | Indexes reopen from `$RUN/collections.json`. An interrupted ingest continues incrementally. The ledger keeps the spend, so the ceiling still holds |
| Ceiling reached early | Stop. Do not raise the ceiling silently | Record it; a raised ceiling needs a new owner approval |
| Pi rebooted | Wi-Fi may join another saved network (Baseline 2): check the address. Start the adapter as above (boot start is off) and resume | As above |

Afterwards: keep the run folder, `proxy.jsonl` and the ledger. Run `swift start` to restore the production services.

## Large-upload retest (668 MiB): not mandatory

**Requirement sources checked**
- The class machine-exercise template (`machine_exercise_2page.pdf`): voice, MCP, context, evaluation and demo sections. It has no corpus-size or upload requirement.
- The class benchmark (me4-rag-bench `SPEC.md`, `ADAPTER.md`): one ingest per pack within 60 minutes. Swift indexed the 2,942-page held-out finance pack in 29.3 min on the Pi. The class packs (1,110 and 1,360 pages) are smaller.

**Where the targets come from.** The 668 MiB / 1,553-file archive (`site-360.zip`) and its targets come from our own Baseline 3 brief:
- inventory within 60 s;
- first native evidence within 3 min;
- 95% native coverage within 15 min.

The archive was our own Baseline 2 stress test.

**Recommendation.** Not mandatory for the submission. Record the 2026-11-29 failure as historical: it predates progressive ingestion and workload isolation. Record what is qualified since:
- Marrowfen 328 MB, cold, full in 61.2 min, 0 OOM;
- the finance pack, 29.3 min;
- Corvane, 780 s.

Run the retest only to claim the Baseline 3 targets at 1,500+ files: about 40 min on the Pi, $0 with captions off.
