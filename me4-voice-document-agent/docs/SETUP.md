# Setup, operation and acceptance testing

## Supported platforms

| Platform | Role | Status |
| --- | --- | --- |
| Raspberry Pi 5, 4 GB, 64-bit Raspberry Pi OS or Debian 13 (aarch64), Python 3.13 | The whole runtime: dashboard, voice, agent, documents, worker | **Software-qualified** on the reference Pi (`a971b6e`, 2026-12-04), including synthetic mixed-format ingestion, citations, calculations, recovery and lifecycle. Physical microphone and speaker acceptance for this candidate remains outstanding. |
| Raspberry Pi 5, 8 GB | Same | Expected to work: the same software, with more memory headroom. Not tested. |
| Raspberry Pi 4, 4 or 8 GB, 64-bit OS | Same | **Expected to work, not tested.** See [Raspberry Pi 4](#raspberry-pi-4). |
| Raspberry Pi 4, 2 GB or less; any 32-bit OS | — | Not supported. The service memory limits assume 4 GB, and the lock has aarch64 wheels only. |
| Windows WSL2, x86_64 | Development, tests and release bundles | Tested in WSL2 |
| Native Linux x86_64 | Development, tests and release bundles | Pinned x86_64 dependencies are provided; not separately hardware-qualified in the recorded evidence |
| macOS | Development and tests | Expected for the pure-Python parts. Not tested. Audio and GPIO need a Pi. |
| Native Windows | Opening the dashboard only | The tests and installer use POSIX features (`fcntl`, file modes). Use WSL2. |
| Any current desktop or mobile browser | Opening the dashboard | Desktop and mobile layouts tested in Chromium. Others not tested. |

### Raspberry Pi 4

What carries over unchanged:
- The same aarch64 wheels: Cortex-A72 and A76 share the ARMv8-A baseline that the wheels target.
- The same USB microphone and speaker.
- The same GPIO pins: gpiozero and lgpio drive both models.
- The same systemd units.

What differs:
- **CPU.** Expect OCR, BGE embedding and indexing to be markedly slower on the older cores; no Pi 4 figures were measured. Answers wait mostly on the cloud model, so they should change less.
- **Memory.** The units allow the dashboard up to 2 GiB and the worker 1.5 GiB. Measured on the Pi 5:
  - idle dashboard: about 360 MiB;
  - qualification gate peak: 758 MiB;
  - during a site build with Chromium: dashboard 454 MiB and worker 270 MiB.
  A 4 GB Pi 4 has the same headroom.
- **Not measured:** the hands-free gate on a Pi 4 (two Silero detectors plus the keyword spotter), and the echo canceller under load.

Treat a Pi 4 as needing its own qualification run (deploy/pi/ACCEPTANCE.md) before it is called supported.

## Installing on a Pi

**Swift runs only when you start it.** The Pi is treated as a shared device: after boot Swift is stopped, and setting it up or updating it never starts it or enables a boot start. `swift start` loads and connects everything a first question needs and returns when Swift is ready. `swift stop` releases every Swift process, the microphone, the speaker and the GPIO pins, and keeps your data, models and indexes. Starting at boot is an explicit opt-in (`swift configure --boot on`).

You need:
- a Raspberry Pi 5 (reference) or Pi 4, 4 GB or more, running 64-bit Raspberry Pi OS or Debian 13 (Python 3.13);
- a USB microphone and a USB speaker, connected before setup;
- an OpenRouter key and a Deepgram key; optionally Tavily and GitHub (see [Credentials](#credentials-and-one-time-sign-ins));
- an internet connection and your password (for `sudo`, to install system packages).

Run everything as your normal user, never with `sudo`.

### First installation

Everything Swift installs stays in one folder, `~/ai231/me4-voice-document-agent`: releases, the Python environment and models in `var/runtime`; settings, keys and the certificate in `var/config`; documents, uploads and tasks in `var/data`; the voice log in `var/log`. Outside it are only the systemd unit files (`~/.config/systemd/user`, where systemd requires them) and the `swift` command link in `~/.local/bin`.

```bash
mkdir -p ~/ai231/me4-voice-document-agent && cd ~/ai231/me4-voice-document-agent
curl -fsSL -o swift https://raw.githubusercontent.com/ercallagon/ai231/main/me4-voice-document-agent/deploy/pi/swift.py
chmod +x swift && ./swift setup   # packages, verified release, models, audio, keys and optional Spotify / Home Assistant
swift start                       # returns when ready; prints the dashboard address
```

`./swift setup` does the whole installation on the Pi, with no other computer:
1. Installs missing system packages (`git`, `openssl`, `python3-venv`, Chromium, GPIO libraries) with `sudo apt-get`.
2. Downloads the latest published release from GitHub and checks it against its published checksum; a mismatch installs nothing. An existing Python environment is reused; a new Pi builds it once from the pinned packages.
3. Finds the USB microphone and speaker, downloads the retrieval, OCR, wake-phrase and voice-activity models (each checked against a pinned SHA-256), and creates the dashboard's certificate and sign-in token.
4. Asks once for each key with hidden input: OpenRouter and Deepgram (required), Tavily and GitHub (optional; Enter skips). Then offers Spotify (guided one-time sign-in) and Home Assistant (address and token). No file needs editing.
5. Checks the configuration, credentials, models and dependencies (seconds), installs the services and the `swift` command, and prints the dashboard sign-in token. It runs no regression tests (a developer check: `setup.py install --run-tests`).

Swift stays stopped and is never enabled at boot. If another program is already called `swift`, the command is `swift-me4`. If `swift` is not found yet, open a new terminal (until then, `./swift` in the folder works). Running `./swift setup` again on an installed Pi changes nothing and points to `swift update` and `swift configure`.

### Updating

```bash
swift update      # latest published release; keeps configuration, keys, data and unchanged packages
```

`update` installs the latest published release with the configuration, keys and data as they are, and reuses the Python environment when the pinned packages are unchanged. A running Swift is restarted on the new version (and the update undoes itself if that start is not healthy); a stopped Swift stays stopped. `swift rollback` returns to the version before the last update. Data that earlier test runs left under `scratch/` is copied into `var/data` and `var/log` by the first update (the scratch copy is left untouched). An installation from before version 1.1 (`~/swift-me4`, `~/.config/me4-voice`) is moved into the folder the same way.

### Keys and integrations

```bash
swift configure                  # every key (hidden; Enter keeps), then offers Spotify and Home Assistant
swift configure --spotify        # one-time Spotify sign-in
swift configure --home-assistant # Home Assistant address and long-lived token
```

The manual, maintainer-level procedure (building bundles, `setup.py` subcommands) is in [UPGRADE.md](../deploy/pi/UPGRADE.md).

### Operation

```bash
swift start                  # warm start; then listens for "Hey Swift" with no browser needed
swift start --mode text      # this start only: no Pi audio (also --mode disarmed: arm it from the dashboard)
swift status                 # running or stopped, readiness, memory, CPU, boot setting, temperature
swift stop                   # stop everything Swift owns and confirm no Swift process remains
swift restart                # stop, then start (after a configuration change)
swift configure              # change keys (hidden input)
swift configure --microphone auto --speaker auto     # detect the USB devices again
swift configure --start-mode text                    # default start without Pi audio (or handsfree, disarmed)
swift configure --boot on    # opt in: start Swift at boot (off by default); --boot off undoes it
swift doctor                 # read-only health check: files, models, audio, keys, automatic starts, update
swift --version
journalctl --user -b -u me4-pi-lan -u me4-pi-lan-jobs   # logs (no document text or secrets)
```

**The dashboard is optional.** Open the address `start` prints (`https://<pi-address>:8765/`) from a laptop or phone on the same network and sign in with the token that setup printed at its end; each browser remembers it for 30 days. The certificate warning is expected; to remove it, import `var/config/tls/ca.pem` on that device once. A fresh installation has no documents yet; upload a ZIP of your documents in the dashboard's Documents view.

**Network changes and dashboard address.** The Pi listens on all network interfaces and the dashboard uses same-origin API and WebSocket paths. `swift start` and `swift status` print the current hostname URL and IPv4 address. Use the Pi's existing mDNS name (`rpi5.local` on the qualified device) as the steady address; its TLS certificate and browser sign-in stay valid as DHCP assigns a different IP. On a phone hotspot, if `.local` does not resolve, open the hotspot's connected-device list and use the current IPv4 shown for the Pi (hostname `rpi5`); the same address is also printed by `swift status` on the Pi. If Swift was already running when the network changed, run `swift restart` once so its certificate includes the new address. This refresh keeps the existing local CA, token, settings and index. No reinstall or reconfiguration is needed. Browser sign-in is remembered for the same browser and origin; changing from the hostname to an IP is a different origin and may require signing in once there. Swift remains manually started, with boot start off.

**Start** returns when the dashboard reports ready. It prints, for example, `Ready in 6.2 s; voice: listening for Hey Swift; everything configured is connected`, or names what needs attention: `speech` (Deepgram), `documents`, `github_reads`, `mcp_services` or `audio`. A part that is not configured is reported, never hidden, and typed questions keep working without voice. If Swift is not healthy within 60 s, `start` stops it again and prints the log command.

**What a start loads.** The two speech MCP children, BGE and its ONNX session for the active index, the index's vectors (one local retrieval, no model call), the GitHub MCP reads and any optional MCP services, a check that the configured microphone and speaker exist (the echo canceller's nodes when it is on), and the durable conversation context. The wake and VAD models load at process start.

**Voice without a browser.** The start mode decides what happens to the microphone once Swift is ready:

| Mode | Set by | Microphone |
| --- | --- | --- |
| `handsfree` | the default (setup installs the wake-phrase models) | opened at start; Swift listens for "Hey Swift" with no dashboard open. The readiness line says `voice: listening for Hey Swift` |
| `disarmed` | `swift configure --start-mode disarmed`, or `swift start --mode disarmed` | closed until a signed-in dashboard selects **Arm Hey Swift** (that tab then owns it) or uses push-to-talk |
| `text` | `swift configure --start-mode text`, or `swift start --mode text` | never opened; Pi voice controls are refused and typed questions work |

`swift start --mode MODE` applies to that start only; `stop` and a reboot return to the configured mode.
- In `handsfree` mode the dashboard is optional. A dashboard that is open shows the live session, and closing the tab changes nothing.
- **Disarm Hey Swift** releases the microphone until someone arms it again or Swift restarts.
- One owner holds the microphone at a time, so push-to-talk needs a disarm first.
- If the capture cannot open (for example, the USB microphone is unplugged), Swift retries three times, 5 s apart. It then reports `voice: microphone did not open` and stays usable by text.

**What a start does not do.** It never resumes an unfinished ZIP import by itself. An import that was still indexing when Swift stopped shows "Import paused when Swift stopped"; select **Resume** in Documents to continue from its saved checkpoints.

**Stop** stops the target, both services, the echo canceller and any import scope, then checks that no process remains in a Swift cgroup. Persistent data (documents, indexes, tasks, conversations, spend, device state) stays on disk and is reused at the next start.

**Restart on failure.** While Swift runs, systemd restarts a crashed service (at most 8 times in 120 s). A stopped Swift stays stopped.

### Credentials and one-time sign-ins

| Service | Needed for | How |
| --- | --- | --- |
| OpenRouter | Answers (required) | asked by `./swift setup`; change it with `swift configure` |
| Deepgram | Voice (required for speech; typing works without) | asked by `./swift setup`; `swift configure` |
| Tavily | Web research (optional) | asked by `./swift setup`; `swift configure` |
| GitHub | Reading, publishing and managing repositories (optional) | A fine-grained token for the repositories Swift may manage: Administration, Contents, Pages, Issues, Pull requests and Actions, read and write. Enter it at `./swift setup` or with `swift configure`. For the official MCP server add `--github-mcp-archive` (UPGRADE.md). |
| Spotify | Music (optional; Premium) | Create an app at developer.spotify.com with the redirect URI `http://127.0.0.1:8876/callback`, then run `python3 ~/ai231/me4-voice-document-agent/var/runtime/releases/REV/src/me4_voice/spotify_auth.py` and follow it. Then `swift restart`. |
| Home Assistant | Smart home (optional) | Enable Home Assistant's **Model Context Protocol Server** integration and create a long-lived access token. Copy `deploy/pi/mcp-services.example.json` to `~/ai231/me4-voice-document-agent/var/config/mcp-services.json` and list the tools to allow. Add `ME4_HOME_ASSISTANT_TOKEN=...` to `~/ai231/me4-voice-document-agent/var/config/credentials/other.env` (mode 600), then `swift restart`. |

A missing optional service never stops Swift. `swift doctor` and the dashboard's System view name what is not configured.

### Optional hardware and features

| Feature | How | Reference |
| --- | --- | --- |
| Hands-free "Hey Swift" | On by default: `./swift setup` installs the wake-phrase and voice-activity models. `swift configure --start-mode text` turns Pi audio off | [README-lan.md](../deploy/pi/README-lan.md#optional-hands-free-setup) |
| Full-duplex barge-in | PipeWire echo canceller: `deploy/pi/setup-echo-cancel.sh`, then `install --set ME4_MICROPHONE=pipewire:me4.aec.source --set ME4_SPEAKER=pipewire:me4.aec.sink --set ME4_PI_ECHO_CANCEL=1`. It then starts and stops with Swift | [README-lan.md](../deploy/pi/README-lan.md#optional-full-duplex-barge-in) |
| RGB LED and TM1637 display | `--set ME4_DEVICE_BACKEND=pi`; the account must be in the `gpio` group | `pi-lan.env.example` |
| Visual answers from photo pixels | `--set ME4_VISUAL_ANSWERS=1` (sends those pixels to the vision model) | `pi-lan.env.example` |
| Weather and time zone | `--set ME4_WEATHER_LOCATION=...`, `--set ME4_TIMEZONE=...` | `pi-lan.env.example` |

## Development computer (WSL2 tested; Linux x86_64 lock provided; macOS untested)

```bash
git clone --filter=blob:none --sparse https://github.com/ercallagon/ai231.git && cd ai231
git sparse-checkout set me4-voice-document-agent && cd me4-voice-document-agent
python3.13 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r deploy/pi/requirements-x86_64.lock
.venv/bin/python -m pip install -r requirements-test.txt
PYTHONPATH=src .venv/bin/python -m pytest -q
```

Reuse an existing qualified Python 3.13 environment when available by pointing `PYTHONPATH` at this checkout's `src`; do not create another environment. The suite makes no provider calls; a socket guard refuses any non-loopback connection. Tests that need optional local assets skip without them:

| Variable | Asset |
| --- | --- |
| `ME4_TEST_GITHUB_MCP` | The official GitHub MCP server binary |
| `ME4_TEST_CHROMIUM` | Headless Chromium (else `chromium` on PATH) |
| `ME4_TEST_TESSDATA` | Tesseract `eng.traineddata` |
| `ME4_TEST_PI_ASSETS` | The two pinned models |
| `ME4_TEST_WAKE_*`, `ME4_TEST_SILERO`, `ME4_TEST_AEC_WAVS` | The wake and room-replay assets |

## Testing with an unfamiliar ("surprise") document set

1. Put the documents in one ZIP. Supported formats: PDF, PPTX, DOCX, XLSX, CSV, Markdown, TXT, PNG and JPEG. Nested folders are fine. Limits are in [ZIP-INTAKE.md](ZIP-INTAKE.md).
2. In **Documents**, choose the ZIP and **Upload and index**.
   - Swift reports when the first files are searchable, usually within seconds.
   - OCR and semantic embedding continue in the background; a progress line shows how far they are.
   - **Make diagrams searchable with cloud vision** appears only when the Pi sets a caption budget. It sends eligible images to the vision model, so leave it off unless the set is approved for cloud processing.
3. Ask questions in **Conversation**, typed or spoken. Cover:
   - a fact on one page, then a follow-up with "it" or "that";
   - an exact figure from a spreadsheet ("What is the total of column X for Y?"); the answer cites file, sheet and rows;
   - a question that needs two documents;
   - a question about a chart or photo (with visual answers on);
   - something the documents do not contain: Swift should say so, not guess;
   - a mixed question ("Compare our policy with the current official guidance").
4. For each answer, open the citation. It shows the original file, page, slide or row, and the quote Swift verified.
5. Note the result per question (correct, partial, abstained, wrong) and the latency shown under the answer. The System view shows the provider spend for the session.

## Demonstration commands

| Say or type | Shows |
| --- | --- |
| "What does the travel policy say about receipts?" then "And for international trips?" | Cited document answer, then a contextual follow-up |
| "What is the total spend for March in the budget?" | Exact table calculation with row citations |
| "What does the latest Raspberry Pi documentation recommend for cooling?" | Verified web quotes, first-party source |
| "Compare our onboarding guide with the official Python packaging guidance" | Documents and web combined (agent) |
| "Set a timer for 10 minutes", "Turn the light blue", "What's the weather in Cebu?" | Local device actions |
| "Play Clair de Lune by Debussy", "Pause the music" | Spotify (when configured) |
| "Turn on the kitchen light" | Home Assistant through MCP (when configured) |
| "What are the open issues in octo/lib and why is CI failing?" | GitHub reads (official MCP) |
| "Create a public repository called tide-clock with a page that shows the next tide, and publish it" | Site task: generate, test in Chromium, publish, verify |
| "In tide-clock, add a dark mode, open a pull request and merge it" | GitHub task on the conversation's repository |
| "Rename tide-clock to tide-times and publish a v1.0 release" | Follow-up management; rename needs the word "rename" |
| "How is the website going?", "Stop that task" | Durable task status and cancellation |
| "Hey Swift … goodbye" (hands-free) | Wake-once session and barge-in |
