# ME4: Voice Document Agent

Swift ME4 is building toward voice-based document Q&A. The current slice is a local CLI for small folders of TXT, Markdown, PDF, and PPTX files.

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

PDF and PPTX ingestion uses native text and PPTX table cells. This slice does not do OCR, interpret diagrams, reconstruct PDF table structure, or run CSV calculations.
