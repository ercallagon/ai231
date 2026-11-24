# Swift ME4

Swift is a Pi-hosted document and web research agent. The laptop opens the dashboard over the LAN. The Pi handles ZIP intake, indexing, original-source citation checks, USB microphone capture, and speaker playback.

## Demo

1. Bring up the Pi and open the authenticated HTTPS dashboard. [Pi setup](deploy/pi/README-lan.md)
2. Open **Documents**, select the professor's ZIP, and choose **Upload and index**. Switch to Conversation when Swift reports searchable evidence. The Pi can continue OCR and semantic embedding in the background. [ZIP workflow and limits](docs/ZIP-INTAKE.md)
3. Ask Swift by typing or use **Start voice** and **Stop voice**. Swift chooses an answer, local utility, document search, public web research, or both sources. Check the original file locator or publisher link beside each quote. Open **Web options** to force web research, limit the domain, or send a question to the worker with **Run in background**.

PDF, PPTX, DOCX, XLSX, CSV, Markdown and TXT are indexed. Spreadsheet and CSV tables also answer exact calculations (totals, averages, counts, minimums, maximums, lookups), cited by file, sheet and row. Follow-ups use server-held conversation context. Conversation persistence and the “Hey Swift” wakeword remain open.

## Data and services

Archives, extracted originals, OCR, and the SQLite index stay on the Pi. OpenRouter receives the current question and, when present, the previous question for routing. Grounded answers send retrieved evidence for quote selection. Deepgram handles speech recognition and synthesis. Automatic web research sends a selected phrase from the current question to Tavily. Use approved documents and provider accounts for the demo. Keep API credentials and TLS private keys in owner-only local files.

The document QA CLI also runs without the dashboard. It supports native-first indexing and can reuse committed OCR and embedding work after interruption. [CLI and ZIP commands](docs/ZIP-INTAKE.md)

## Focused tests

From the ME4 directory on Linux with SQLite FTS5 and OpenSSL:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
PYTHONPATH=src .venv/bin/python -m pytest -q \
  tests/test_document_qa.py tests/test_progressive_ingest.py \
  tests/test_visual_hints.py tests/test_visual_answers.py \
  tests/test_zip_intake.py tests/test_corpus_upload.py \
  tests/test_dashboard_api.py tests/test_pi_lan_dashboard.py tests/test_voice_auth.py tests/test_speech_mcp.py \
  tests/test_agent_turn.py tests/test_pi_ptt.py tests/test_research.py tests/test_jobs.py
```

These tests use synthetic fixtures and local sockets. They do not require downloads of model weights or live calls to AI providers. [Submission status](docs/STATUS.md) · [Architecture decisions](docs/DECISIONS.md)
