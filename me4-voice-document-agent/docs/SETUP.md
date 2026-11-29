# Setup, operation and acceptance testing

## Supported platforms

| Platform | Role | Status |
| --- | --- | --- |
| Raspberry Pi 5, 4 GB, 64-bit Raspberry Pi OS or Debian 13 (aarch64), Python 3.13 | The whole runtime: dashboard, voice, agent, documents, worker | **Physically tested** (reference device) through Baseline 2 (`57e7ecf`). Later candidates are qualified on the laptop and wait for the Pi. |
| Raspberry Pi 5, 8 GB | Same | Expected to work: the same software, with more memory headroom. Not tested. |
| Raspberry Pi 4, 4 or 8 GB, 64-bit OS | Same | **Expected to work, not tested.** See [Raspberry Pi 4](#raspberry-pi-4). |
| Raspberry Pi 4, 2 GB or less; any 32-bit OS | — | Not supported. The service memory limits assume 4 GB, and the lock has aarch64 wheels only. |
| Linux x86_64 and Windows WSL2 | Development, tests, release bundles | Tested (WSL2) |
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

```bash
curl -fsSLO https://raw.githubusercontent.com/ercallagon/ai231/main/me4-voice-document-agent/deploy/pi/swift.py
python3 swift.py setup
```

`setup` does the whole installation on the Pi itself, with no other computer:
1. Installs missing system packages (`git`, `openssl`, `python3-venv`, Chromium, GPIO libraries) with `sudo apt-get`.
2. Downloads the latest approved release from GitHub, and builds and checks every pinned Python package. It is placed only if it matches the checksum published with the release and every file matches its own checksum. A mismatch installs nothing.
3. Finds the USB microphone and speaker, and downloads the retrieval, OCR, wake-phrase and voice-activity models, each checked against a pinned SHA-256. It creates the dashboard's certificate and sign-in token.
4. Asks for each missing key with hidden input (Enter skips an optional one) and stores it in an owner-only file.
5. Checks the configuration, credentials, models and dependencies (a few seconds), installs the services, and installs the `swift` command. Regression tests are a developer check, not part of setup (`setup.py install --run-tests`).

The first installation takes about 10–20 minutes, mostly the download and the tests. Swift stays stopped. Then:

```bash
swift start      # "Swift is ready … voice: listening for Hey Swift"
```

If another program is already called `swift`, such as the Swift programming language, setup leaves it alone and installs the command as `swift-me4`. Use that name in place of `swift`. If a new terminal is needed before `swift` is found, setup says so. To keep Swift running after you log out of SSH, setup suggests `sudo loginctl enable-linger $USER`. This never makes Swift start at boot.

**Options.**
- `python3 swift.py setup --microphone plughw:CARD=...,DEV=0 --speaker ...` chooses the audio devices.
- `swift setup --download-only` downloads and verifies a release without installing it.

### Updating

```bash
swift update     # installs the latest approved release; data, keys and settings are kept
swift rollback   # returns to the version before the last update
```

`update` checks the same checksums and runs the same tests before switching. If Swift was running, it is started again on the new version, and the update undoes itself if that start is not healthy. A stopped Swift stays stopped. Only the installed version and the one `rollback` returns to are kept on disk.

An installation from before the `swift` command upgrades the same way: download `swift.py` as above and run `python3 swift.py setup`. Existing keys, settings and data are found and kept. Nothing is asked again, and the old boot start, if any, is removed.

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

**The dashboard is optional.** Open `https://<pi-name>.local:8765/` from a laptop or phone on the same network. Import `~/.config/me4-voice/tls/ca.pem` on that device once, checking it against the fingerprint setup printed. Sign in with the token: `grep -m1 '^ME4_VOICE_TOKEN=' ~/.config/me4-voice/credentials/voice.env | cut -d= -f2-`. A fresh installation has no documents yet; upload a ZIP of your documents in the dashboard's Documents view.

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
| OpenRouter | Answers (required) | asked by `swift setup`; change it with `swift configure` |
| Deepgram | Voice (required for speech; typing works without) | asked by `swift setup`; `swift configure` |
| Tavily | Web research (optional) | asked by `swift setup`; `swift configure` |
| GitHub | Reading, publishing and managing repositories (optional) | A fine-grained token for the repositories Swift may manage: Administration, Contents, Pages, Issues, Pull requests and Actions, read and write. Enter it at `swift setup` or with `swift configure`. For the official MCP server add `--github-mcp-archive` (UPGRADE.md). |
| Spotify | Music (optional; Premium) | Create an app at developer.spotify.com with the redirect URI `http://127.0.0.1:8876/callback`, then run `python3 ~/swift-me4/releases/REV/src/me4_voice/spotify_auth.py` and follow it. Then `swift restart`. |
| Home Assistant | Smart home (optional) | Enable Home Assistant's **Model Context Protocol Server** integration and create a long-lived access token. Copy `deploy/pi/mcp-services.example.json` to `~/.config/me4-voice/mcp-services.json` and list the tools to allow. Add `ME4_HOME_ASSISTANT_TOKEN=...` to `~/.config/me4-voice/credentials/other.env` (mode 600), then `swift restart`. |

A missing optional service never stops Swift. `swift doctor` and the dashboard's System view name what is not configured.

### Optional hardware and features

| Feature | How | Reference |
| --- | --- | --- |
| Hands-free "Hey Swift" | On by default: `swift setup` installs the wake-phrase and voice-activity models. `swift configure --start-mode text` turns Pi audio off | [README-lan.md](../deploy/pi/README-lan.md#optional-hands-free-setup) |
| Full-duplex barge-in | PipeWire echo canceller: `deploy/pi/setup-echo-cancel.sh`, then `install --set ME4_MICROPHONE=pipewire:me4.aec.source --set ME4_SPEAKER=pipewire:me4.aec.sink --set ME4_PI_ECHO_CANCEL=1`. It then starts and stops with Swift | [README-lan.md](../deploy/pi/README-lan.md#optional-full-duplex-barge-in) |
| RGB LED and TM1637 display | `--set ME4_DEVICE_BACKEND=pi`; the account must be in the `gpio` group | `pi-lan.env.example` |
| Visual answers from photo pixels | `--set ME4_VISUAL_ANSWERS=1` (sends those pixels to the vision model) | `pi-lan.env.example` |
| Weather and time zone | `--set ME4_WEATHER_LOCATION=...`, `--set ME4_TIMEZONE=...` | `pi-lan.env.example` |

## Development computer (Linux, WSL2; macOS untested)

```bash
git clone --filter=blob:none --sparse https://github.com/ercallagon/ai231.git && cd ai231
git sparse-checkout set me4-voice-document-agent && cd me4-voice-document-agent
python3.13 -m venv .venv && .venv/bin/python -m pip install -r requirements-test.txt
PYTHONPATH=src .venv/bin/python -m pytest -q
```

The suite makes no provider calls; a socket guard refuses any non-loopback connection. Tests that need optional local assets skip without them:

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
