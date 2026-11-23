# Pi-hosted Swift dashboard

The existing Swift dashboard is served at `https://rpi5.local:8765/`. Use `https://192.168.100.103:8765/` if the demo Pi still has that address and the browser cannot resolve mDNS. Both names must appear in the TLS certificate. Reserve the fallback IP on the demo network or issue a new certificate when it changes.

Import only the public Pi CA certificate, `ca.pem`, into the laptop's trusted root store. Check its SHA-256 fingerprint over the trusted setup connection first. Keep the CA signing key and the server key private. The dashboard posts the access token to the Pi over HTTPS and uses a host-bound secure session cookie. Browser microphone permission is disabled. Start voice opens the Pi's microphone. Wait until the dashboard shows Listening, speak near the Pi, and select Stop voice. The Pi plays the reply through its USB speaker. The dashboard displays the transcript and citations.

## Install on the Pi

1. Use the existing ME4 Python environment, a ready progressive SQLite index, and the exact ALSA identifiers from `arecord -l` and `aplay -l`. The user service account must be able to open both devices before any desktop login. Keep the original documents at the indexed paths.
2. Run `bash deploy/pi/setup-lan-tls.sh configs/lan-tls.local.d rpi5.local 192.168.100.103` using the Pi's actual hostname and IP. The command creates a new private directory. The leaf expires after 90 days. For renewal generate into a fresh directory, then update the service configuration.
3. Set `ME4_VOICE_TOKEN` to an independently generated random token of at least 32 characters in the deployed ME4 project's owner-only `configs/voice.local.env`. Keep the Deepgram and OpenRouter keys in the established owner-only provider files. Provide the token only to authorized dashboard users through a private channel. Enter it in the sign-in form.
4. Copy the adapted `pi-lan.env.example` to `~/.config/me4-voice/pi-lan.env` and the service to `~/.config/systemd/user/me4-pi-lan.service`. Make sure the configured log and database directories exist. Enable lingering for the service account with `loginctl enable-linger USER`, then run `systemctl --user daemon-reload` and `systemctl --user enable --now me4-pi-lan.service`.
5. Use the Pi's private LAN. Check deployment with `systemctl --user status me4-pi-lan.service` and `journalctl --user -b -u me4-pi-lan.service`. On a power cycle, check that the dashboard becomes reachable without login. Then do a single audible Start/Stop turn and compare its answer against the original source.

ZIP intake is available in **Documents** and from the Pi command line. The LAN service needs `ME4_UPLOADS_DIR` and `ME4_TESSDATA` to enable the browser workflow. [ZIP intake](../../docs/ZIP-INTAKE.md)

Web Research uses the existing Tavily and OpenRouter configuration. For background research, install and enable `me4-pi-lan-jobs.service`. It uses the existing worker and the same `ME4_JOBS_DB`. The worker needs access to the same private OpenRouter and Tavily configuration as the dashboard.
