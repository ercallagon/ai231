# ZIP intake

## Browser workflow

Open **Documents** in the authenticated Pi dashboard. Choose or drop a ZIP, then select **Upload and index**. The progress bar covers transfer to the Pi. During extraction and indexing, the status lists searchable files, passages, pending OCR, and skipped formats. Wait for **You can ask questions now**, then open **Conversation**. Native evidence is searchable before OCR and semantic enrichment finish.

The Pi keeps each archive, extracted originals, and progressive database in a private upload directory. A new archive becomes the active corpus when it first has searchable passages. Unreadable archives and interrupted transfers leave the previous corpus available. Reloading the browser restores status. If the Pi service restarts after accepting the archive, it continues the import using the saved files and checkpoints. A stopped indexing operation can be resumed in Documents. Earlier corpora remain on disk.

To enable browser intake, configure the Pi HTTPS service with `--uploads-dir`, `--tessdata` and `--bge-model`. Allow time for larger archives and scanned pages. ZIP data is extracted and indexed locally. A live document answer sends retrieved excerpts to the configured model provider.

Voice uses the dashboard's Pi USB Start and Stop controls, or the optional hands-free “Hey Swift” mode ([SETUP.md](SETUP.md#optional-hardware-and-features)).

## Pi command-line workflow

Run on the Pi from the ME4 project with the existing document environment active. Keep datasets under the ignored `data/` directory and use a fresh directory and database name for each archive.

```bash
mkdir -p data
export PYTHONPATH=src
python -m me4_voice.zip_intake "/path/to/professor.zip" data/demo-originals
python -m me4_voice --db data/demo.sqlite ingest data/demo-originals --progressive \
  --tessdata /path/to/tessdata --bge-model /path/to/bge-small
```

Start ingest after ZIP intake exits successfully. Intake reports each file's relative path, size and disposition. Keep the extracted folder in place for source verification and resumable indexing. From a second Pi terminal, run `python -m me4_voice --db data/demo.sqlite status` to see index coverage. The existing `ask` command accepts questions while enrichment runs. Live model answering requires a configured ME4 OpenRouter key.

PDF, PPTX, DOCX, XLSX, CSV, MD and TXT go to document ingest; CSV and XLSX tables are also stored for exact calculations. Other formats are reported as unsupported. A malformed member is reported by ingest while the other files are indexed. Hidden entries are skipped. Intake supports unencrypted stored and deflated ZIP members and rejects unsafe names, special files and path collisions. Limits are 2 GiB on the archive, 4 GiB expanded, 256 MiB per member and 10,000 entries, with a 512 MiB storage reserve. Those are intake limits. Corpus-scale performance has only been measured through 190 MiB on the Pi.

The Pi verified a new synthetic ZIP on 2026-11-23. Native evidence was verified at 0.55 s from intake and full enrichment finished at 8.56 s. Chromium returned 12 status responses during enrichment, all under 9 ms. The offline trial used a selected original quote and the production verifier. Provider-backed answering and physical audio were outside the trial.
