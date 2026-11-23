# ME4: Voice Document Agent

Swift ME4 is building toward voice-based document Q&A. The current CLI answers questions using verified excerpts from local TXT, Markdown, PDF, and PPTX files.

## Local document Q&A

From the ME4 directory on a Python installation with SQLite FTS5:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export PYTHONPATH=src
mkdir -p data
.venv/bin/python -m me4_voice --db data/documents.sqlite ingest /path/to/documents
.venv/bin/python -m me4_voice --db data/documents.sqlite ask "How long does the Juniper pump wait before restart?"
```

Configure `ME4_OPENROUTER_API_KEY` in the environment or put it in Git-ignored `configs/openrouter.local.env` with mode `0600`. Ingest is local and replaces the evidence index for that database. Ask sends the question and up to six retrieved text excerpts to OpenRouter. Use it only with documents approved for that route.

JSON output includes the answer or an abstention, evidence IDs, absolute original paths, locators, timing, and provider usage when a request is made. Answers consist of verified excerpts. Unknown IDs, altered quotes, and changed originals cause abstention. Reingest after editing a source. Exact quotation checks do not prove a quote is relevant, so inspect the cited location when accuracy matters.

Default PDF and PPTX ingestion uses native text and PPTX table cells.

## Resumable native-first ingest

On Linux or WSL with Python 3.11 or later, use a separate SQLite database on a local filesystem. Install `fastembed==0.9.1` in the same environment. Supply the qualified BGE-small ONNX directory containing `model_optimized.onnx` and its tokenizer and config files, plus the directory containing Tesseract's `eng.traineddata`.

```bash
.venv/bin/python -m me4_voice --db data/progressive.sqlite ingest /path/to/documents \
  --progressive --tessdata /path/to/tessdata --bge-model /path/to/bge-small
```

Open a second terminal with the same environment while that command runs.

```bash
.venv/bin/python -m me4_voice --db data/progressive.sqlite status
.venv/bin/python -m me4_voice --db data/progressive.sqlite ask "How long does the Juniper pump wait before restart?"
```

Native FTS5 is searchable after its first commit. `status` shows pending OCR files, passage and vector counts, and extraction failures. Run the same ingest command again after interruption. It hashes originals again and reuses committed work. The current file or embedding batch can run again if interrupted before commit. Edited and removed sources invalidate their old evidence and vectors.

After enrichment, pass `--bge-model /path/to/bge-small` to `ask` to use exact BGE search. With enrichment pending, queries use FTS5 and report partial coverage. Selective OCR adds searchable text from large embedded images. Diagram interpretation, PDF table reconstruction and CSV calculations remain outside this CLI.

## Laptop voice page

Install the voice dependency in the same environment and put a Deepgram key in Git-ignored `configs/deepgram.local.env` as `ME4_DEEPGRAM_API_KEY=…` with mode `0600`. Then start the page against an existing index:

```bash
.venv/bin/python -m pip install -r requirements-voice.txt
.venv/bin/python -m me4_voice.voice_server --db data/documents.sqlite --log data/voice-turns.jsonl
```

Open http://localhost:8765 in Chrome or Edge on the laptop, including from Windows when the server runs in WSL. Hold the button or Space, ask, and release.

- **Providers:** speech goes to Deepgram (Nova-3 recognition, Aura-2 voice). The transcript and up to six retrieved excerpts go to OpenRouter, exactly as `ask` does.
- **Display:** the page shows the transcript, the verified quote, the original file and location, and timings.
- **Keyterms:** Nova-3 is prompted with terms taken from indexed headings and names. Use `--no-index-keyterms` to disable this.
- **Access:** by default the server binds only `127.0.0.1`. To serve the Pi client over the LAN, put `ME4_VOICE_TOKEN=<at least 32 characters>` in `configs/voice.local.env` (mode `0600`). The token is then required on every request, and a browser signs in once at `http://localhost:8765/?token=<token>`. See [deploy/pi/README.md](deploy/pi/README.md) for the Pi package and its remaining network and hardware prerequisites.

## Background web research jobs

Web Research needs a Tavily key in Git-ignored `configs/tavily.local.env` as `ME4_TAVILY_API_KEY=…` with mode `0600`. To run research as durable background jobs, start the page with a job database and run the single worker in a second terminal:

```bash
.venv/bin/python -m me4_voice.voice_server --db data/documents.sqlite --jobs-db data/jobs.sqlite
.venv/bin/python -m me4_voice.jobs --db data/jobs.sqlite worker
```

In Web Research, choose **Run in background**. The job ID is stored at once. The job keeps running if the page closes, and its status and verified sources appear under Background jobs. `me4_voice.jobs --db data/jobs.sqlite status [ID]` shows the same record and its event log.

If the worker stops between provider calls, it resumes on restart. If it stops during a Tavily or OpenRouter call, the job becomes `interrupted` and is not called again automatically. Choose **Retry** (or run `me4_voice.jobs … retry ID`) after deciding the repeat is acceptable; a retry reuses a stored search.
