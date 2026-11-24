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

3. Copy `pi-lan.env.example` to `~/.config/me4-voice/pi-lan.env`. Adapt the path prefix and use the actual input/output devices listed by `arecord -l` and `aplay -l`. The upload directory must be owner-only. Create the parent directories for the log and job database.
4. Install the two service templates for the user account. An administrator may need to enable lingering to start the services at boot before an interactive login.

   ```bash
   mkdir -p ~/.config/systemd/user
   install -m 0644 deploy/pi/me4-pi-lan.service deploy/pi/me4-pi-lan-jobs.service ~/.config/systemd/user/
   loginctl enable-linger "$USER"
   systemctl --user daemon-reload
   systemctl --user enable --now me4-pi-lan.service me4-pi-lan-jobs.service
   ```

5. On the laptop, import only the public `ca.pem` into the trusted certificate store after checking its SHA-256 fingerprint against the setup output. Open `https://<pi-hostname>.local:8765/` or the certificate-matched IP and enter the dashboard token. Use a private LAN. Keep both the server key and CA signing key private.

In the dashboard, **Start voice** opens Pi audio. Wait for **Listening**, speak near the Pi, then select **Stop voice**. The reply plays on the Pi and the browser displays the transcript and original citations. [Browser ZIP workflow](../../docs/ZIP-INTAKE.md)

The dashboard starts and supervises its two local stdio speech MCP children on demand. The existing voice requirements install the pinned SDK. The speech children use the existing Deepgram configuration and open no listening ports. The System view reports each MCP service's local readiness, the latest voice request ID, and provider and server timings. A ready MCP service has local credentials configured. The actual provider turn confirms connectivity.

Check boot and service health with `systemctl --user status me4-pi-lan.service me4-pi-lan-jobs.service` and `journalctl --user -b -u me4-pi-lan.service`.
