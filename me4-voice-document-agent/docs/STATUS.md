# Swift ME4 status

ME4 is a project skeleton on `main`. No integrated application, boot service, or live ME4 provider path is qualified.

## Verified in isolated trials

- **Document ingest:** A 5.02 MiB synthetic TXT, MD, CSV, PDF, and PPTX corpus indexed in 2.93 s median with PDF tables. A native-text-first comparison took 0.50 s. FTS5 put the expected source and locator first for 11 of 11 lexical probes with tables indexed. DuckDB produced the exact aggregate over a 75,000-row file. Three malformed files were rejected and later files still indexed.
- **Durable execution:** Complete. A standard-library SQLite worker and DBOS/SQLite each passed 10 trials, including eight forced crashes per candidate. Both preserved the job ID and avoided duplicate mock writes. Median restart to recovered terminal status was 116 ms for SQLite and 2.18 s for DBOS. The SQLite worker was selected for one supervised executor.
- Detailed methods and raw results remain local in ignored `scratch/architecture-review.md`, `scratch/ingest-feasibility/`, and `scratch/durability-feasibility/`.

## Next work and blockers

- **Next:** Run an isolated OpenRouter comparison on a small synthetic text, table, and image set. Score answer and citation accuracy, abstention, schema validity, latency, and actual usage. Select a model before integration.
- Qualify headless Pi microphone and speaker, boot supervision, network recovery, and direct dashboard access. Confirm the demo laptop, private LAN, and whether selected dataset excerpts may leave the device.
- Confirm the demo ingest window and required coverage. Larger corpora, OCR and visual-only discovery, natural paraphrases, and arbitrary deck rendering remain unqualified.
- Integrate a cited document QA vertical slice after its dependencies qualify. Then verify voice interruption isolation, job lookup across reconnects, and freshness of web evidence. GitHub execution stays optional and needs scoped authorization and remote completion checks.
