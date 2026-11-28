# ME4 Pi voice client: deployment package

> **Superseded legacy package; not installed by `setup.py`.** Production Swift is standalone on the Pi: `me4-pi-lan` (dashboard, Pipecat voice, LangGraph turns, ZIP intake, OCR, BGE and the persistent index) and `me4-pi-lan-jobs` (durable tasks). See [UPGRADE.md](UPGRADE.md) and [README-lan.md](README-lan.md). This thin client of a laptop server is kept only for reference; do not install it.

The Pi is a thin client. It opens a WebSocket to the laptop's `me4_voice.voice_server` and streams recorded speech. It receives the transcript, the grounded answer with its citation, and the spoken reply audio. Documents, provider keys and all model calls stay on the laptop.

**Not installed or tested on a Pi yet.** The software was tested on the laptop with recorded speech only. No microphone, speaker, button or wake word is part of this package.

## Contents

| File | Purpose |
| --- | --- |
| `src/me4_voice/pi_client.py` | Client. Its only dependency is aiohttp 3.14.5 (`requirements-voice.txt`), which has Python 3.13 aarch64 wheels. |
| `me4-pi-client.service` | systemd unit template: boot start, restart on failure, journal logs, sandboxing |
| `pi-client.env.example` | Backend hostname/URL (`ME4_VOICE_SERVER`). Holds no secret. |
| `build-bundle.sh` | `bash deploy/pi/build-bundle.sh OUT_DIR` writes a tarball of only the files above |

## How the client behaves

- **Backend address:** a hostname, `host:port` or `ws(s)://` URL. The name is resolved again on every connection attempt, so neither side needs a fixed IP.
- **Connection:** the Pi always initiates it.
  - In service mode it stays connected and reconnects indefinitely, waiting 0.5 s at first and doubling up to 30 s.
  - A one-off `--wav`/`--check` run gives up after a bounded number of attempts.
  - A dead link is detected by 20 s WebSocket heartbeats.
- **Turns:** service mode answers `/var/lib/me4-voice/inbox/*.wav` files (mono PCM16 16 kHz; write `name.wav.part`, then rename).
  - Each question moves to `done/` or `failed/` with a JSON result: transcript, answer, citations, timings and errors.
  - The reply audio goes to `replies/NAME-reply.wav` at 24 kHz.
  - A turn interrupted mid-way is **not** replayed.
- **Token:** sent as `Authorization: Bearer …`.
  - The server checks it on every page, socket and API request when it is configured.
  - Exit status 3 means the token was rejected, and the unit then stays stopped instead of restart-looping.
- **Logs:** one JSON line per event (`started`, `connect_retry`, `connected`, `disconnected`, `turn`, `unauthorized`).

## Manual prerequisites (all still outstanding)

1. **Same reachable network.** Pi and laptop must be on one LAN with client-to-client traffic allowed; guest Wi‑Fi and some campus networks isolate clients.
   - Give the laptop a name the Pi can resolve: router DNS, a DHCP reservation, or mDNS `NAME.local`.
   - Check with `getent hosts NAME` on the Pi.
2. **Windows/WSL LAN access** (Windows admin; the server runs inside WSL2, which is NAT-only by default). Choose one:
   - **Mirrored networking (preferred):**
     - Add `[wsl2]` / `networkingMode=mirrored` to `%UserProfile%\.wslconfig`, then run `wsl --shutdown`.
     - Allow inbound TCP 8765 for WSL, Private profile only: `New-NetFirewallHyperVRule -Name ME4Voice -DisplayName "ME4 voice" -Direction Inbound -VMCreatorId '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}' -Protocol TCP -LocalPorts 8765`.
     - Start the server with `--host 0.0.0.0`.
   - **NAT with a port proxy:**
     - Run `netsh interface portproxy add v4tov4 listenport=8765 listenaddress=0.0.0.0 connectport=8765 connectaddress=<WSL eth0 IP>`.
     - Add a Private-profile firewall rule for TCP 8765.
     - Start the server with `--host <WSL eth0 IP>`.
     - The WSL IP changes after reboots, so the proxy must be updated.
   - Either way, never point a port proxy at `127.0.0.1`. The server always requires the token once it is configured, so this does not open a bypass, but keep the exposure explicit.
3. **Credential provisioning.**
   - Generate the token once with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. The server requires at least 32 characters.
   - Laptop: put `ME4_VOICE_TOKEN=<token>` in `configs/voice.local.env` (mode 0600, Git-ignored). The server refuses a non-loopback `--host` without it.
     - With the token set, a browser signs in once at `http://localhost:8765/?token=<token>`. That sets an HttpOnly cookie and removes the token from the address bar.
   - Pi: put the token in `/etc/me4-voice/voice-token` (root:root, 0600).
   - `ws://` sends the token in cleartext on the LAN. That is acceptable only on a private network; `wss://` would need TLS in front of the server.
4. **Pi installation** (not done). On Raspberry Pi OS 64-bit with Python 3.11–3.13:
   ```bash
   sudo useradd --system --home-dir /nonexistent --shell /usr/sbin/nologin me4voice
   sudo mkdir -p /opt/me4-voice /etc/me4-voice && sudo tar -xzf me4-pi-client-*.tar.gz -C /opt/me4-voice
   sudo python3 -m venv /opt/me4-voice/.venv
   sudo /opt/me4-voice/.venv/bin/pip install -r /opt/me4-voice/requirements-voice.txt
   sudo install -m 0644 /opt/me4-voice/deploy/pi/pi-client.env.example /etc/me4-voice/pi-client.env   # then edit the name
   sudo install -m 0600 /dev/null /etc/me4-voice/voice-token                                         # then paste the token
   sudo PYTHONPATH=/opt/me4-voice/src /opt/me4-voice/.venv/bin/python -m me4_voice.pi_client \
     --server "$(sed -n 's/^ME4_VOICE_SERVER=//p' /etc/me4-voice/pi-client.env)" --token-file /etc/me4-voice/voice-token --check
   sudo install -m 0644 /opt/me4-voice/deploy/pi/me4-pi-client.service /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now me4-pi-client
   journalctl -u me4-pi-client -f
   ```
   For a software test on the Pi, copy a recorded question in as `inbox/q.wav.part` and rename it to `q.wav`. Then read `done/q.json` and `replies/q-reply.wav`.
5. **Actual Pi audio qualification.**
   - Still to do: microphone capture into the inbox, a turn trigger (button, GPIO or wake word), speaker playback of the replies, and the unit's device access (see the note in the unit).
   - Echo, noise, speech-end to first-sound latency, and audibility must be measured on the hardware.
   - None of this is covered by the software tests.
