# Reversible Pi upgrade and short acceptance

Use this procedure to move the running `me4-pi-lan` dashboard and its worker to a tested commit. Every step before **Switch** leaves the running services untouched. **Rollback** takes about a minute and restores the previous configuration, the service files and both databases exactly.

Run it only with authorization and with no voice session in progress. Replace `REV` with the commit being deployed, for example `8b581d8`.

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
- `ME4_DEVICE_DB=$HOME/swift-me4/data/devices.sqlite`, written as an absolute path because systemd does not expand `$HOME`
- Optional: `ME4_DEVICE_BACKEND=pi`. Set it only when the LED and TM1637 display are wired as in ME3 (BCM 17/27/22 and 23/24). Leave it unset to keep the device actions simulated.
- Optional: the hands-free and echo-cancel settings used in the room sessions (see `pi-lan.env.example`).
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

## 6. Short integrated acceptance (about 10 minutes)

Use the dashboard at `https://<pi>:8765/`. Record each result as PASS or FAIL with the time.

1. **System view.** Documents, Voice, Background worker and Devices cards are green or show the expected state. The Devices card reads *Simulated* or *Pi GPIO* and must never read *Pi unavailable* when the Pi backend is set.
2. **Typed document question.** Ask one question about the current index. The answer cites a file and location.
3. **Mixed ZIP.** Upload a small mixed ZIP containing PDF, PPTX, DOCX, XLSX, CSV, one photo and one corrupt file.
   - Each file shows its status, and the corrupt file fails alone.
   - Ask one fact from the photo (cited `image`) and one table total (cited by sheet and rows).
4. **Devices.** Type each command and check the result:
   - "turn on the light": the light, or the Devices card, shows on.
   - "set a timer for 1 minute": the display, or the card, counts down, then shows 00:00.
   - "remind me to check the filters": the reminder appears.
   - "call Mum": Swift declines, and no receipt is written.
5. **Site task, local only.** "Build a one-page tide clock with a Next tide button." The task tests 1–5 behaviour checks in Chromium and completes without publishing.
6. **Voice.** Only if a voice session is separately authorized: say "Hey Swift" once, ask one question, then interrupt the reply. Record the time to silence.
7. **Restart durability.** Run `systemctl --user restart me4-pi-lan`. Reload the dashboard: the reminder and light state are still shown, and a timer that finished while stopped is listed as missed.
