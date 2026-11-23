# Swift ME4

Swift is a Pi-hosted document and web research agent. The laptop opens the dashboard over the LAN. The Pi handles ZIP intake, indexing, original-source citation checks, USB microphone capture, and speaker playback.

## Demo

1. Bring up the Pi and open the authenticated HTTPS dashboard. [Pi setup](deploy/pi/README-lan.md)
2. Open **Documents**, select the professor's ZIP, and choose **Upload and index**. Switch to Conversation when Swift reports searchable evidence. The Pi can continue OCR and semantic embedding in the background. [ZIP workflow and limits](docs/ZIP-INTAKE.md)
3. Ask a document question or use **Start voice** and **Stop voice**. Check the quoted evidence and original file with its page, slide, or section. Enable **Web research** explicitly for web questions. **Run in background** sends a web question to the supervised worker and exposes status in **Tasks**.

PDF, PPTX, Markdown and TXT are indexed. CSV files are retained for separate calculations. DOCX and XLSX are reported and skipped. Automatic source routing, contextual follow-ups, and the “Hey Swift” wakeword remain open.

## Data and services

Archives, extracted originals, OCR, and the SQLite index stay on the Pi. The configured OpenRouter model receives a question and the retrieved evidence needed to answer it. Deepgram handles speech recognition and synthesis. Web research sends the question to Tavily and uses OpenRouter to select quotes. Use approved documents and provider accounts for the demo. Keep API credentials and TLS private keys in owner-only local files.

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
  tests/test_dashboard_api.py tests/test_pi_lan_dashboard.py tests/test_voice_auth.py \
  tests/test_pi_ptt.py tests/test_research.py tests/test_jobs.py
```

These tests use synthetic fixtures and local sockets. They do not require downloads of model weights or live calls to AI providers. [Submission status](docs/STATUS.md) · [Architecture decisions](docs/DECISIONS.md)
