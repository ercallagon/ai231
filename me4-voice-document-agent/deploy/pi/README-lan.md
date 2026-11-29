# Pi-hosted Swift dashboard

The demo uses a Raspberry Pi 5 with ARM64 Raspberry Pi OS or Debian, Python with SQLite FTS5, OpenSSL, and ALSA utilities (`arecord` and `aplay`). Run the dashboard and job worker as the same unprivileged Pi account. Verify that this account can access the USB microphone and speaker, including before desktop login.

## Install dependencies and local assets

From the ME4 project directory on the Pi:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-pi.txt
.venv/bin/python -c 'import sqlite3; sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE probe USING fts5(text)")'
mkdir -p data/bge-small data/tessdata
revision=aa8f8b060edb00e03bfdd08813a2949946c8ba55
for file in config.json model_optimized.onnx special_tokens_map.json tokenizer.json tokenizer_config.json; do
  curl --fail --location --output "data/bge-small/$file" \
    "https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q/resolve/$revision/$file"
done
curl --fail --location --output data/tessdata/eng.traineddata \
  https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/eng.traineddata
sha256sum -c docs/PI-ASSETS.sha256
```

If the Pi has no document index yet, create a small local starter index so the dashboard can start before the professor supplies the ZIP:

```bash
mkdir -p data/starter
printf 'Swift is ready for a document archive.\n' > data/starter/README.txt
PYTHONPATH=src .venv/bin/python -m me4_voice --db data/demo.sqlite ingest data/starter \
  --progressive --tessdata data/tessdata --bge-model data/bge-small
```

Keep original files at the paths recorded in the index.

## Private configuration and startup

1. Run `bash deploy/pi/setup-lan-tls.sh configs/lan-tls.local.d swift-pi.local 192.0.2.10`. Replace the example hostname and address with the Pi's actual values. Reserve the fallback address where possible. The script issues a 90-day server certificate. For renewal, issue into a new private directory and update the two TLS paths in the environment file.
2. Put the following assignments in the project's ignored `configs/` directory. Set each file to mode `0600`. Enter actual values privately and keep them out of version control.

   | File | Variable |
   | --- | --- |
   | `deepgram.local.env` | `ME4_DEEPGRAM_API_KEY` |
   | `openrouter.local.env` | `ME4_OPENROUTER_API_KEY` |
   | `tavily.local.env` | `ME4_TAVILY_API_KEY` for web research |
   | `voice.local.env` | `ME4_VOICE_TOKEN`, an independently generated random token of at least 32 characters |

3. Copy `pi-lan.env.example` to `~/ai231/me4-voice-document-agent/var/config/pi-lan.env`. Adapt the path prefix and use the actual input/output devices listed by `arecord -l` and `aplay -l`. The upload directory must be owner-only. Create the parent directories for the log and job database.
4. Install the service templates and `me4.target` for the user account, then start Swift on request. Nothing is enabled: Swift stays stopped after boot unless you opt in with `systemctl --user enable me4.target`. Lingering keeps a started Swift running after you log out. (`deploy/pi/setup.py` does all of this for you; see [SETUP.md](../../docs/SETUP.md).)

   ```bash
   mkdir -p ~/.config/systemd/user
   install -m 0644 deploy/pi/me4-pi-lan.service deploy/pi/me4-pi-lan-jobs.service deploy/pi/me4.target ~/.config/systemd/user/
   sudo loginctl enable-linger "$USER"
   systemctl --user daemon-reload
   systemctl --user start me4.target      # returns when the dashboard is ready; stop with: systemctl --user stop me4.target
   ```

5. On the laptop, import only the public `ca.pem` into the trusted certificate store after checking its SHA-256 fingerprint against the setup output. Open `https://<pi-hostname>.local:8765/` or the certificate-matched IP and enter the dashboard token. Use a private LAN. Keep both the server key and CA signing key private.

In the dashboard, **Start voice** opens Pi audio. Wait for **Listening**, speak near the Pi, then select **Stop voice**. The reply plays on the Pi and the browser displays the transcript and original citations. [Browser ZIP workflow](../../docs/ZIP-INTAKE.md)

### Optional hands-free setup

`python3 swift.py setup` (or `setup.py init`, and `setup.py install` for an older configuration) downloads the GigaSpeech Zipformer INT8 keyword models, `tokens.txt`, the BPE model, the Sherpa Silero ONNX export and writes `hey-swift-keywords.txt`, each checked against a pinned SHA-256 (Silero: `9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6`), into `~/ai231/me4-voice-document-agent/var/runtime/data/wake/`, and sets the three paths. `ME4_ASSETS_FROM=DIR` copies them from `DIR/wake/` instead. Swift loads local paths and does not download at startup. [Sherpa keyword assets](https://k2-fsa.github.io/sherpa/onnx/kws/index.html) · [Silero model download](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx)

After `python3 swift.py start`, Swift listens for the wake phrase without any browser (start mode `handsfree`, the default with these assets; `--mode disarmed` or `ME4_START_MODE=disarmed` restores arming from a dashboard tab). Speak the phrase once and ask successive questions without it. Say “goodbye”, “end session”, or “that's all” to end the session, or “stop” to stop a reply. After 60 seconds without speech, say the wake phrase again. Set `ME4_SESSION_IDLE_S` to change that timeout (5–600 seconds). Select **Disarm Hey Swift** before using push-to-talk. In `handsfree` mode closing a tab keeps the Pi listening; in `disarmed` mode closing the tab that armed it releases the microphone. `python3 swift.py stop` always releases it. Run any standalone F8 recorder in a separate session with audio ownership released.

While a reply plays, the default gate discards microphone frames and resumes after a short playback tail.

### Optional full-duplex barge-in

With PipeWire echo control, Swift keeps listening while it speaks. Speaking stops the reply, and that speech becomes the next question. No wake phrase is needed during the session. Swift's own echo-cancelled voice cannot start a turn.

1. Find the physical node names with `wpctl status -n`. Render and install the canceller:

   ```bash
   deploy/pi/setup-echo-cancel.sh <alsa_input.…> <alsa_output.…>
   ```

2. Switch both devices together and turn the canceller on, then restart Swift: `setup.py install --set ME4_MICROPHONE=pipewire:me4.aec.source --set ME4_SPEAKER=pipewire:me4.aec.sink --set ME4_PI_ECHO_CANCEL=1`, then `setup.py restart`. The canceller then starts and stops with Swift (it is never enabled at boot by itself) and, while it runs, owns the USB microphone and speaker, so `plughw` devices are unavailable. **System** shows echo control on the Audio row.

To roll back, install again with the two `plughw` devices and `--set ME4_PI_ECHO_CANCEL=0`, then `setup.py restart`; stopping Swift stops the canceller and returns the USB devices. Push-to-talk works in both modes. The playback reference is Swift's own reply only. Other Pi audio is not cancelled.

### Service health

The dashboard starts its two local stdio speech MCP children during its warm start and supervises them; a child that exits is reopened on the next request. The existing voice requirements install the pinned SDK. The speech children use the existing Deepgram configuration and open no listening ports. The System view reports each MCP service's local readiness, the latest voice request ID, and provider and server timings. A ready MCP service has local credentials configured. The actual provider turn confirms connectivity.

Check service health with `setup.py status` (or `systemctl --user status me4-pi-lan.service me4-pi-lan-jobs.service`) and `journalctl --user -b -u me4-pi-lan.service`.
