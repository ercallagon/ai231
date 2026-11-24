# Reversible Pi upgrade and short acceptance

Use this procedure to move the running `me4-pi-lan` dashboard and its worker to a tested commit. Every step before **Switch** leaves the running services untouched. **Rollback** takes about a minute and restores the previous configuration, the service files and both databases exactly.

Run it only with authorization and with no voice session in progress. Replace `REV` with the commit being deployed.

**Qualified candidate: `5c8db61`.** On 2026-11-24 an isolated copy on the Pi, with the qualified dependency path below, gave:
- preflight `Ready.` against the real `pi-lan.env` plus the two additions in step 2;
- 138 ARM64 tests passing, with the real `/usr/bin/chromium` and Tesseract data;
- 55 s wall time and 348 MB peak;
- no leftover browser processes or profiles.

The deployed services were not touched. The 13 skipped tests need the official GitHub MCP binary, which is not installed on the Pi.

## 1. Stage the release (services keep running)

On the development machine:

```bash
git archive --format=tar REV me4-voice-document-agent/src me4-voice-document-agent/deploy \
  me4-voice-document-agent/requirements*.txt \
  | ssh PI 'set -eu; D=$HOME/swift-me4/releases/REV; test ! -e "$D"; mkdir -p "$D"; tar -x -C "$D" --strip-components=1'
```

On the Pi, reuse the ARM64 dependency builds already qualified there. Keep their order: later entries supply only the packages the earlier ones lack.

| Path entry | Supplies | Qualified by |
|---|---|---|
| `~/swift-me4/releases/REV/src` | Swift | this release |
| `…/room-acceptance/room-20261124-124707/deps` | `mcp` 2.3.0, `sherpa-onnx` 2.0.1 | hands-free room sessions |
| `…/pi-document-qualification/run.kJ1zvI5j/dashboard-deps` | `aiohttp` 3.14.5 | running dashboard |
| `…/pi-document-qualification/run.kJ1zvI5j/.venv/lib/python3.13/site-packages` | PyMuPDF with Tesseract, python-pptx, FastEmbed, onnxruntime | document qualification |
| `/usr/bin/python3.13` (system) | `gpiozero` 2.0.1, `lgpio` 0.2.2 from Raspberry Pi OS | preflight on 2026-11-24 |

## 2. Prepare the new environment file (still nothing switched)

```bash
cd ~/.config/me4-voice
install -m 600 pi-lan.env pi-lan.env.REV
```

In `pi-lan.env.REV`, change only these lines and keep every other value:

- `ME4_PYTHON=/usr/bin/python3.13`
- `PYTHONPATH=` the four path entries above, joined with `:`
- `ME4_DEVICE_DB=$HOME/swift-me4/data/devices.sqlite`, written as an absolute path because systemd does not expand `$HOME`. Swift creates the missing directory on first start, and preflight checks that it can.
- `ME4_CHROMIUM=/usr/bin/chromium`, so site tasks run their behaviour checks in the Pi's Chromium. Without it, sites get only the static checks, and the dashboard says so.
- Optional: `ME4_DEVICE_BACKEND=pi`. Set it only when the LED and TM1637 display are wired as in ME3 (BCM 17/27/22 and 23/24). Leave it unset to keep the device actions simulated.
- Optional: the hands-free and echo-cancel settings used in the room sessions (see `pi-lan.env.example`).
- Fresh web research needs a Tavily key, and the Pi has none today: research answers then say "web research isn't configured". If authorized, put `ME4_TAVILY_API_KEY=…` in an owner-only file (`install -m 600`). Add it as one more `EnvironmentFile=` line in both drop-ins, `me4-pi-lan.service.d/` and `me4-pi-lan-jobs.service.d/`, beside the existing OpenRouter file. Never put it in `pi-lan.env` or in Git.
- Leave `ME4_VISUAL_ANSWERS` unset. Only if the owner agrees to send photo pixels to the vision model, set `ME4_VISUAL_ANSWERS=1`.
- Optional GitHub publishing: install the ARM64 `github-mcp-server` v2.1.0. Verify `github-mcp-server_Linux_arm64.tar.gz` with `sha256sum -c` against the release's `checksums.txt` (`34d5a268…3a22`). Then set `ME4_GITHUB_MCP_COMMAND` and a fine-grained `ME4_GITHUB_TOKEN`. Without a token, sites stay local.

## 3. Preflight (read-only)

```bash
cd ~/swift-me4/releases/REV
PYTHONPATH="…the same four entries…" /usr/bin/python3.13 -m me4_voice.preflight --env ~/.config/me4-voice/pi-lan.env.REV
```

Continue only when it prints `Ready.` Preflight starts nothing, opens no device and never prints values.

## 4. Back up, then switch

```bash
B=~/swift-me4/backups/before-REV; mkdir -p -m 700 "$B"
cp -p ~/.config/me4-voice/pi-lan.env "$B/"
cp -p ~/.config/systemd/user/me4-pi-lan.service ~/.config/systemd/user/me4-pi-lan-jobs.service "$B/"
setting() { grep -E "^$1=" ~/.config/me4-voice/pi-lan.env | tail -1 | cut -d= -f2-; }   # never source the file
ME4_JOBS_DB=$(setting ME4_JOBS_DB); ME4_DB=$(setting ME4_DB)
backup() { python3 -c 'import sqlite3, sys; sqlite3.connect(sys.argv[1]).backup(sqlite3.connect(sys.argv[2]))' "$1" "$2"; }
backup "$ME4_JOBS_DB" "$B/jobs.sqlite"            # online, consistent copies (no sqlite3 CLI on the Pi)
backup "$ME4_DB" "$B/documents.sqlite"
install -m 600 ~/.config/me4-voice/pi-lan.env.REV ~/.config/me4-voice/pi-lan.env
install -m 644 ~/swift-me4/releases/REV/deploy/pi/me4-pi-lan.service \
  ~/swift-me4/releases/REV/deploy/pi/me4-pi-lan-jobs.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user restart me4-pi-lan.service me4-pi-lan-jobs.service
```

The existing drop-ins in `me4-pi-lan*.service.d/` keep supplying the provider keys.

Health check, within 30 s:

```bash
systemctl --user is-active me4-pi-lan me4-pi-lan-jobs
journalctl --user -u me4-pi-lan -n 20 --no-pager     # expect "Device actions: …" and no traceback
curl -sk -o /dev/null -w '%{http_code}\n' https://localhost:8765/   # 401: up, and refusing unauthenticated use
```

## 5. Rollback

Roll back if any health or acceptance step fails:

```bash
B=~/swift-me4/backups/before-REV
systemctl --user stop me4-pi-lan.service me4-pi-lan-jobs.service
install -m 600 "$B/pi-lan.env" ~/.config/me4-voice/pi-lan.env
install -m 644 "$B/me4-pi-lan.service" "$B/me4-pi-lan-jobs.service" ~/.config/systemd/user/
setting() { grep -E "^$1=" ~/.config/me4-voice/pi-lan.env | tail -1 | cut -d= -f2-; }   # never source the file
ME4_JOBS_DB=$(setting ME4_JOBS_DB); ME4_DB=$(setting ME4_DB)
cp -p "$B/jobs.sqlite" "$ME4_JOBS_DB"; rm -f "$ME4_JOBS_DB-wal" "$ME4_JOBS_DB-shm"
cp -p "$B/documents.sqlite" "$ME4_DB"; rm -f "$ME4_DB-wal" "$ME4_DB-shm"
systemctl --user daemon-reload && systemctl --user start me4-pi-lan.service me4-pi-lan-jobs.service
```

The previous code directories are never modified. The device database is new and the old code ignores it.

## 6. Demo acceptance (about 15 minutes, reversible)

Run this at `https://<pi>:8765/` in one browser conversation. Record PASS or FAIL with the time for each step. Any FAIL means rollback (step 5).

The steps leave only these traces, all removed by rollback: new turns, one local site task, the restored device state, and an uploaded corpus (the previous index stays available).

1. **System view.** The Documents, Voice, Background worker and Devices cards show their expected state.
2. **Unfamiliar documents.** Upload a ZIP the agent has never seen: PDF, PPTX, DOCX, XLSX or CSV, one photo, and one corrupt file.
   - Every file reports its status, and the corrupt one fails alone.
   - Ask one fact. The answer cites a file and location.
   - Ask a follow-up that uses "it" or "those" ("And what tools does it need?"). It resolves from the earlier turn and cites again.
3. **Exact calculation.** "What is the total of <column> for <value>?" The answer gives the exact figure and cites the sheet, rows and column.
4. **Fresh research** (only with the Tavily key and authorized paid calls). "What's the latest news on <current topic>?"
   - The spoken and dashboard citations carry a date.
   - If the newest source is old, Swift says how old.
   - Ask "And what about <related item>?" as a follow-up.
   - Without a key, Swift must say web research isn't configured, and must not answer from memory.
5. **Mixed answer** (with the key). "Compare <fact from the documents> with the current <public standard>." The answer has one document citation and one dated web citation.
6. **Natural conversation.** Say "never mind" in the middle: nothing is cancelled. Then "What can you do?": a short direct answer with no citations.
7. **Task continuity.**
   - "Build a one-page <topic> site with a <button> that <does something>." Swift starts it without claiming success.
   - "Also make the heading bigger." The change waits behind the build.
   - "What's running?" names both tasks truthfully.
   - Run `systemctl --user restart me4-pi-lan-jobs` during the build, then reload the dashboard. The tasks show interrupted or resumed. "Continue the last task" resumes with finished steps reused.
   - "What did you finish?" names the site with its behaviour-check count, and says it is not published.
8. **Restart durability.** Run `systemctl --user restart me4-pi-lan` and reload. The conversation, the tasks, and any reminder or light state are still shown.
9. **Voice** (only if a voice session is separately authorized). Say "Hey Swift" once, ask one document question, then interrupt the reply. Record the time to silence and check the task list is unchanged.

**Pass:** steps 1–3 and 6–8 pass, plus 4–5 when the key is configured. Step 9 is separate hardware evidence. Mock and offline results never count toward this acceptance.
