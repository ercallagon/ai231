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

## One-time installation on a Pi

**Swift runs only when you start it.** The Pi is treated as a shared device: after boot Swift is stopped, and installing or upgrading never enables or starts it. `setup.py start` loads and connects everything a first question needs and returns when Swift is ready. `setup.py stop` releases every Swift process, the microphone, the speaker and the GPIO pins, and keeps your data, models and indexes. Starting at boot is an explicit opt-in (`setup.py boot on`).

You need:
- a Raspberry Pi 5 (reference) or Pi 4, 4 GB or more, running 64-bit Raspberry Pi OS or Debian 13 with Python 3.13;
- a USB microphone and a USB speaker;
- `git`, `openssl` and `python3-venv` (`sudo apt-get install -y git openssl python3-venv`);
- an OpenRouter key and a Deepgram key; optionally Tavily, GitHub, Spotify and Home Assistant.

Run every Pi command as the account that will own Swift, never as root. Set the release once per shell:

```bash
TAG=<release tag from docs/HANDOVER.md, e.g. me4-capability-rc-REV>; REV=${TAG##*-}
```

### Fresh installation

1. **Build the full bundle** (code plus every pinned wheel, about 252 MiB) from the tag on a Linux or WSL computer with [uv](https://docs.astral.sh/uv/) and network access to PyPI, then copy it to the Pi. Building it on the Pi itself with uv should work the same way but has not been verified.

   ```bash
   git clone --filter=blob:none --no-checkout https://github.com/ercallagon/ai231.git swift-src && cd swift-src
   git sparse-checkout set --no-cone /me4-voice-document-agent/ && git -c advice.detachedHead=false checkout --detach "$TAG"
   UV=$(command -v uv) python3 me4-voice-document-agent/deploy/pi/build_release.py bundle HEAD ~/swift-release
   ssh USER@PI mkdir -p swift-me4 && scp ~/swift-release/swift-me4-$REV-aarch64.tar.gz* USER@PI:swift-me4/
   ```

2. **Unpack and verify it on the Pi.**

   ```bash
   cd ~/swift-me4 && sha256sum -c swift-me4-$REV-aarch64.tar.gz.sha256
   mkdir -p releases && tar -x -C releases -f swift-me4-$REV-aarch64.tar.gz
   (cd releases/$REV && sha256sum -c --quiet SHA256SUMS)
   SETUP=~/swift-me4/releases/$REV/deploy/pi/setup.py
   ```

3. **Prepare the Pi once.** `init` finds the USB microphone and speaker (`--microphone`/`--speaker plughw:CARD=...,DEV=0` override it), downloads the two pinned models and checks their SHA-256 (`--assets-from DIR` copies them instead), issues the dashboard's TLS certificate, creates the sign-in token and writes `~/.config/me4-voice/pi-lan.env`. It refuses if a configuration already exists. Linger keeps a started Swift running after you log out of SSH; it does not start Swift at boot.

   ```bash
   python3 $SETUP init
   sudo loginctl enable-linger "$USER"
   ```

4. **Install.** `install` builds the Python environment offline from the bundle's hashed wheels, installs missing system packages with `sudo apt-get`, asks for each key with hidden input (Enter skips an optional one) and stores it in its own owner-only file under `~/.config/me4-voice/credentials/`. It runs preflight and the ARM64 qualification tests (2.5–8 min), backs up, and installs the units. Swift stays stopped.

   ```bash
   python3 $SETUP install --add-credential deepgram openrouter tavily github
   ```

5. **Check the keys, then start.** `credentials` makes free, read-only requests to each configured provider and prints whether the key is accepted, with its limit or usage; it never prints a key. `start` returns once Swift is ready (see [Operation](#operation)).

   ```bash
   python3 $SETUP credentials
   python3 $SETUP start
   ```

6. **Trust the certificate and sign in.** Import `~/.config/me4-voice/tls/ca.pem` on each laptop or phone, checking it against the fingerprint `init` printed. Open `https://<pi-name>.local:8765/` and enter the token from `~/.config/me4-voice/credentials/voice.env` (read it on the Pi with `cat`).

Running `init` or `install` again at the same release changes nothing.

### Upgrading an existing installation

Code-only releases (requirements unchanged) are built on the Pi straight from the GitHub tag, and the SHA-256 recorded with the release proves the Pi runs exactly the published code. Follow [UPGRADE.md step 1, "From GitHub"](../deploy/pi/UPGRADE.md#1-stage-the-approved-release-services-keep-running), then:

```bash
SETUP=~/swift-me4/releases/$REV/deploy/pi/setup.py
python3 $SETUP check          # read-only: environment, credentials found, what will change
python3 $SETUP credentials    # read-only: the existing keys are reused; this confirms the providers accept them
python3 $SETUP install        # gate, stop a running Swift, back up, switch; Swift stays stopped
python3 $SETUP start
```

`install --start` starts Swift once after the switch and rolls back by itself if it is not healthy. An upgrade from a release that enabled the services at boot (Baseline 2 and earlier) removes that boot start and says so. Existing credentials are collected from where the running services find them; you are asked only for ones that are missing.

### Operation

```bash
python3 $SETUP start      # warm start; with hands-free configured the Pi then listens for "Hey Swift"
python3 $SETUP start --mode text       # this start only: no Pi audio (also: --mode disarmed, --mode handsfree)
python3 $SETUP status     # each service's state, memory and CPU time, readiness, boot setting, temperature
python3 $SETUP stop       # stop everything Swift owns and confirm no Swift process remains
python3 $SETUP restart    # stop, then start (after a configuration change)
python3 $SETUP boot on    # opt in: start Swift at boot (off by default); boot off undoes it
python3 $SETUP rollback   # restore the state before the last install; add --start to run the restored release
journalctl --user -b -u me4-pi-lan -u me4-pi-lan-jobs   # logs (no document text or secrets)
```

**Start** returns when the dashboard reports ready (systemd `Type=notify`). It prints, for example, `Ready in 6.2 s; everything configured is connected`, or names what needs attention: `speech` (Deepgram), `documents`, `github_reads`, `mcp_services` or `audio`. A part that is not configured is reported, never hidden, and typed questions keep working without voice. If the dashboard is not healthy within 60 s, `start` stops Swift again and prints the log command. After a start, `/api/status` carries the same readiness under `lifecycle`.

**What a start loads.** The two speech MCP children, BGE and its ONNX session for the active index, the index's vectors (one local retrieval, no model call), the GitHub MCP reads and any optional MCP services, a check that the configured microphone and speaker exist (the echo canceller's nodes when it is on), and the durable conversation context. The wake and VAD models load at process start.

**Voice without a browser.** The start mode decides what happens to the microphone once Swift is ready:

| Mode | Set by | Microphone |
| --- | --- | --- |
| `handsfree` | default when the three hands-free paths are set; or `ME4_START_MODE=handsfree` | opened at start; Swift listens for "Hey Swift" with no dashboard open. The readiness line says `voice: listening for Hey Swift` |
| `disarmed` | default without hands-free assets; or `ME4_START_MODE=disarmed` | closed until a signed-in dashboard selects **Arm Hey Swift** (that tab then owns it) or uses push-to-talk |
| `text` | `ME4_START_MODE=text` | never opened; Pi voice controls are refused and typed questions work |

`setup.py start --mode MODE` (and `restart --mode`) applies to that start only; `stop` and a reboot return to the configured mode. In `handsfree` mode the dashboard is optional: a dashboard that is open shows the live session, **Disarm Hey Swift** releases the microphone until someone arms it again or Swift restarts, and closing the tab changes nothing. One owner holds the microphone at a time, so push-to-talk needs a disarm first. If the capture cannot open (for example, the USB microphone is unplugged), Swift retries three times, 5 s apart, then reports `voice: microphone did not open` and stays usable by text.

**What a start does not do.** It never resumes an unfinished ZIP import by itself. An import that was still indexing when Swift stopped shows "Import paused when Swift stopped"; select **Resume** in Documents to continue from its saved checkpoints.

**Stop** stops the target, both services, the echo canceller and any import scope, then checks that no process remains in a Swift cgroup. Persistent data (documents, indexes, tasks, conversations, spend, device state) stays on disk and is reused at the next start.

**Restart on failure.** While Swift runs, systemd restarts a crashed service (at most 8 times in 120 s). A stopped Swift stays stopped.

### Credentials and one-time sign-ins

| Service | Needed for | How |
| --- | --- | --- |
| OpenRouter | Answers (required) | `install --add-credential openrouter` |
| Deepgram | Voice (required for speech; typing works without) | `install --add-credential deepgram` |
| Tavily | Web research (optional) | `install --add-credential tavily` |
| GitHub | Reading, publishing and managing repositories (optional) | A fine-grained token for the repositories Swift may manage: Administration, Contents, Pages, Issues, Pull requests and Actions, read and write. Use `install --add-credential github`. For the official MCP server add `--github-mcp-archive` (UPGRADE.md). |
| Spotify | Music (optional; Premium) | Create an app at developer.spotify.com with the redirect URI `http://127.0.0.1:8876/callback`, then run `python3 ~/swift-me4/releases/REV/src/me4_voice/spotify_auth.py` and follow it. Then `setup.py restart`. |
| Home Assistant | Smart home (optional) | Enable Home Assistant's **Model Context Protocol Server** integration and create a long-lived access token. Copy `deploy/pi/mcp-services.example.json` to `~/.config/me4-voice/mcp-services.json` and list the tools to allow. Add `ME4_HOME_ASSISTANT_TOKEN=...` to `~/.config/me4-voice/credentials/other.env` (mode 600), then `setup.py restart`. |

A missing optional service never stops Swift. Preflight and the dashboard's System view name what is not configured.

### Optional hardware and features

| Feature | How | Reference |
| --- | --- | --- |
| Hands-free "Hey Swift" | Install `requirements-handsfree.txt`, supply ME3's keyword and VAD models, set the three `ME4_WAKE_*`/`ME4_SILERO_MODEL` paths | [README-lan.md](../deploy/pi/README-lan.md#optional-hands-free-setup) |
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
