# Swift ME4 status

ME4 has a working local document Q&A CLI on a small synthetic fixture. Voice, boot services, and background execution are not integrated.

## Verified vertical slice

- Indexed four TXT, Markdown, PDF, and PPTX files into 12 FTS5 passages in 906 ms. Three live Gemini requests returned a 45-second restart wait at Markdown line 9, a 60°C staging temperature at PPTX slide 2, and an abstention for a missing serial number. Both cited locations were checked against the original files.
- Retrieval took 0.42–0.43 ms, provider responses took 1.15–1.95 s, and total answer time was 1.15–1.95 s (inside the CLI, excluding interpreter startup). OpenRouter reported 460 input and 454 output tokens and $0.00079600 total. Results are local under ignored `scratch/cli-vertical-slice/`.

## Verified in isolated trials

- **Document ingest:** A 5.02 MiB synthetic TXT, MD, CSV, PDF, and PPTX corpus indexed in 2.93 s median with PDF tables. A native-text-first comparison took 0.50 s. FTS5 put the expected source and locator first for 11 of 11 lexical probes with tables indexed. DuckDB produced the exact aggregate over a 75,000-row file. Three malformed files were rejected and later files still indexed.
- **Durable execution:** Complete. A standard-library SQLite worker and DBOS/SQLite each passed 10 trials, including eight forced crashes per candidate. Both preserved the job ID and avoided duplicate mock writes. Median restart to recovered terminal status was 116 ms for SQLite and 2.18 s for DBOS. The SQLite worker was selected for one supervised executor.
- **OpenRouter qualification:** Gemini 3.1 Flash Lite and GPT-5.4 Mini each passed 8/8 synthetic cases, including two abstentions and two diagram questions. Gemini was faster and cheaper on the matched set. GPT-OSS-120B passed 5/6 text cases and returned an unsupplied table evidence ID. OpenRouter reported $0.00611430 in total charges, including the smoke.
- Detailed methods and raw results remain local in ignored `scratch/architecture-review.md`, `scratch/ingest-feasibility/`, and `scratch/durability-feasibility/`.

## Next work and blockers

- **Next:** Test the CLI on a small unseen folder and question set. Check retrieval misses, non-answering but valid excerpts, and latency before extending it to voice.
- Qualify headless Pi microphone and speaker, boot supervision, network recovery, and direct dashboard access. Confirm the demo laptop, private LAN, and whether selected dataset excerpts may leave the device.
- Confirm the demo ingest window and required coverage. Larger corpora, OCR and visual-only discovery, natural paraphrases, and arbitrary deck rendering remain unqualified.
- Connect voice and durable tasks after the CLI passes. GitHub execution stays optional.
