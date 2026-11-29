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

You need:
- a Pi with a USB microphone and a USB speaker;
- Python 3.13 (Raspberry Pi OS ships it), `git` and `openssl`;
- an OpenRouter key and a Deepgram key;
- optionally Tavily, GitHub, Spotify and Home Assistant.

All commands run as the account that will own the services, never root.

1. **Get the release.** A first install needs a full bundle: code plus every pinned wheel (about 252 MiB). Build it on a Linux or WSL computer from a pushed tag, then copy it to the Pi, following [UPGRADE.md step 1](../deploy/pi/UPGRADE.md#1-stage-the-approved-release-services-keep-running), "From the laptop". Later code-only upgrades build on the Pi straight from GitHub.
2. **Prepare the Pi once.** `init` refuses to run if a configuration already exists. It:
   - writes `~/.config/me4-voice/pi-lan.env` for this account;
   - finds the USB microphone and speaker;
   - downloads the two pinned models and verifies their SHA-256 (`--assets-from DIR` copies them instead);
   - issues the dashboard's TLS certificate;
   - creates the sign-in token.

   ```bash
   python3 ~/swift-me4/releases/REV/deploy/pi/setup.py init
   sudo loginctl enable-linger "$USER"     # start Swift at boot without logging in
   ```

3. **Install.** `install` builds the Python environment offline from the bundle's hashed wheels, and installs missing system packages with `sudo apt-get`. It also:
   - asks for the keys with hidden input;
   - stores each key in its own owner-only file under `~/.config/me4-voice/credentials/`;
   - runs preflight and the ARM64 qualification tests;
   - starts both services, and rolls back automatically if they are not healthy.

   ```bash
   python3 ~/swift-me4/releases/REV/deploy/pi/setup.py install --add-credential deepgram openrouter tavily github
   ```

   Press Enter at a prompt to skip an optional key.
4. **Trust the certificate and sign in.**
   - Import `~/.config/me4-voice/tls/ca.pem` on each laptop or phone. Check it against the fingerprint `init` printed.
   - Open `https://<pi-name>.local:8765/` and enter the token from `~/.config/me4-voice/credentials/voice.env`.

Running `init` or `install` again at the same release changes nothing.

### Credentials and one-time sign-ins

| Service | Needed for | How |
| --- | --- | --- |
| OpenRouter | Answers (required) | `install --add-credential openrouter` |
| Deepgram | Voice (required for speech; typing works without) | `install --add-credential deepgram` |
| Tavily | Web research (optional) | `install --add-credential tavily` |
| GitHub | Reading, publishing and managing repositories (optional) | A fine-grained token for the repositories Swift may manage: Administration, Contents, Pages, Issues, Pull requests and Actions, read and write. Use `install --add-credential github`. For the official MCP server add `--github-mcp-archive` (UPGRADE.md). |
| Spotify | Music (optional; Premium) | Create an app at developer.spotify.com with the redirect URI `http://127.0.0.1:8876/callback`, then run `python3 ~/swift-me4/releases/REV/src/me4_voice/spotify_auth.py` and follow it. Restart the dashboard. |
| Home Assistant | Smart home (optional) | Enable Home Assistant's **Model Context Protocol Server** integration and create a long-lived access token. Copy `deploy/pi/mcp-services.example.json` to `~/.config/me4-voice/mcp-services.json` and list the tools to allow. Add `ME4_HOME_ASSISTANT_TOKEN=...` to `~/.config/me4-voice/credentials/other.env` (mode 600), then restart. |

A missing optional service never stops Swift. Preflight and the dashboard's System view name what is not configured.

### Optional hardware and features

| Feature | How | Reference |
| --- | --- | --- |
| Hands-free "Hey Swift" | Install `requirements-handsfree.txt`, supply ME3's keyword and VAD models, set the three `ME4_WAKE_*`/`ME4_SILERO_MODEL` paths | [README-lan.md](../deploy/pi/README-lan.md#optional-hands-free-setup) |
| Full-duplex barge-in | PipeWire echo canceller: `deploy/pi/setup-echo-cancel.sh` | [README-lan.md](../deploy/pi/README-lan.md#optional-full-duplex-barge-in) |
| RGB LED and TM1637 display | `--set ME4_DEVICE_BACKEND=pi`; the account must be in the `gpio` group | `pi-lan.env.example` |
| Visual answers from photo pixels | `--set ME4_VISUAL_ANSWERS=1` (sends those pixels to the vision model) | `pi-lan.env.example` |
| Weather and time zone | `--set ME4_WEATHER_LOCATION=...`, `--set ME4_TIMEZONE=...` | `pi-lan.env.example` |

### Day-to-day operation

```bash
systemctl --user status me4-pi-lan.service me4-pi-lan-jobs.service     # status
systemctl --user restart me4-pi-lan.service                            # restart after a configuration change
systemctl --user stop me4-pi-lan.service me4-pi-lan-jobs.service       # stop (they start again at boot)
journalctl --user -b -u me4-pi-lan.service                             # logs (no document text or secrets)
python3 ~/swift-me4/releases/REV/deploy/pi/setup.py check               # what an install would change (read-only)
python3 ~/swift-me4/releases/NEW/deploy/pi/setup.py install             # upgrade (UPGRADE.md: from a GitHub tag)
python3 ~/swift-me4/releases/NEW/deploy/pi/setup.py rollback            # undo the last install
```

Both services start at boot and restart on failure. Each upgrade backs up the configuration and databases before it switches.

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
