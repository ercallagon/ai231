# Swift ME4 status

ME4 has a working local document Q&A CLI, including an opt-in resumable ingest mode qualified on the 190 MiB synthetic fixture. A laptop browser voice slice passes replayed-audio tests with live providers. Physical microphone and speaker use, boot services, and background execution are not yet verified or integrated.

## Verified vertical slice

- Indexed four TXT, Markdown, PDF, and PPTX files into 12 FTS5 passages in 906 ms. Three live Gemini requests returned a 45-second restart wait at Markdown line 9, a 60°C staging temperature at PPTX slide 2, and an abstention for a missing serial number. Both cited locations were checked against the original files.
- Retrieval took 0.42–0.43 ms, provider responses took 1.15–1.95 s, and total answer time was 1.15–1.95 s (inside the CLI, excluding interpreter startup). OpenRouter reported 460 input and 454 output tokens and $0.00079600 total. Results are local under ignored `scratch/cli-vertical-slice/`.
- **Progressive CLI:** Native FTS5 was searchable in 2.87 s and a live answer cited `handling.txt` line 1 by 4.89 s while OCR was pending. Two forced stops during OCR and BGE preserved committed work. The run completed in 427 s with 1,822 passages and vectors, 429 MiB peak writer RSS, and zero extraction failures. The final restart reused 256 native files and 16 vectors, performed no OCR, and encoded the remaining 1,806 passages. An unchanged rerun did zero extraction or embedding work. The dense CLI then returned 62 seconds from original PDF page 2. Evidence is in ignored `scratch/progressive-ingest/`.
- **Voice slice (replayed audio, live providers):** `python -m me4_voice.voice_server` serves a push-to-talk page. Audio flows Deepgram Nova-3 streaming STT → unchanged ME4 `ask` → Aura-2 TTS streamed back to the page, with the original citation shown.
  - **Fixture runs:** 6/6 automated turns passed. Two frozen Aura-2 speech fixtures were streamed in real time over the page's WebSocket protocol, 3 times each. Transcripts were exact. The answerable case cited `03-runbook.md` Commissioning / Restart line 9, with the quote re-read from the original. The missing serial number abstained with no source. Response audio was clean and a Nova-3 round trip confirmed the spoken content. No provider errors.
  - **Latency (server-side medians):** STT finalize 226 ms, document QA 1.24 s, TTS first byte 832 ms. Stop to first audio sent was 2.50 s (max 3.34 s).
  - **Keyterms:** before keyterms were derived from indexed headings and names, Nova-3 misheard "restart" as "we start" in 6 of 9 runs. Answers and citations were still correct.
  - **Browser-level (headless Chromium, virtual mic from the frozen fixtures, no physical audio):** both cases passed with the real page, real mouse push-to-talk, and live providers. The run was repeated on full Chromium with `--autoplay-policy=user-gesture-required`.
    - Transcripts were exact. The cited answer and the abstention rendered correctly. There were no JavaScript, console, or WebSocket errors once an empty favicon removed the only observed 404s.
    - Received audio bytes equalled the bytes the server sent. Every buffer was scheduled in a `running` 24 kHz context.
    - Release to transcript shown took 547–579 ms. Release to playback scheduled took 2.63–3.49 s, about 150 ms more than the server's stop to first audio sent.
    - Windows PowerShell reached the WSL server on `localhost` over HTTP and WebSocket in 35 ms. Edge and Chrome are installed on Windows.
  - **Not yet verified:** physical microphone, speaker, acoustic latency, and a Windows-side browser session. Evidence is in ignored `scratch/voice-slice/` and `scratch/voice-browser/`.

## Verified in isolated trials

- **Document ingest:** A 5.02 MiB synthetic TXT, MD, CSV, PDF, and PPTX corpus indexed in 2.93 s median with PDF tables. A native-text-first comparison took 0.50 s. FTS5 put the expected source and locator first for 11 of 11 lexical probes with tables indexed. DuckDB produced the exact aggregate over a 75,000-row file. Three malformed files were rejected and later files still indexed.
- **Durable execution:** Complete. A standard-library SQLite worker and DBOS/SQLite each passed 10 trials, including eight forced crashes per candidate. Both preserved the job ID and avoided duplicate mock writes. Median restart to recovered terminal status was 116 ms for SQLite and 2.18 s for DBOS. The SQLite worker was selected for one supervised executor.
- **OpenRouter qualification:** Gemini 3.1 Flash Lite and GPT-5.4 Mini each passed 8/8 synthetic cases, including two abstentions and two diagram questions. Gemini was faster and cheaper on the matched set. GPT-OSS-120B passed 5/6 text cases and returned an unsupplied table evidence ID. OpenRouter reported $0.00611430 in total charges, including the smoke.
- **Retrieval qualification:** On a new 25-question holdout, local BGE-small and hosted dense each found all required passages within six, versus 20/25 for FTS5. Local had 8.8 ms median warm retrieval versus 945 ms over ten hosted queries. Local is selected for the next opt-in mode. Baseline A is unchanged. Both trials are preserved in ignored `scratch/`.
- **Blind visual discovery:** Selective Tesseract OCR plus local BGE retrieved all 11 fresh answer-bearing originals within three; native FTS5 found 4/11. Matched live scoring was 10/12 versus 3/12, including citations and abstention. A two-case source-label recheck fixed the observed table and Birch Clinic misattributions. Textless diagram discovery remains unqualified. Evidence is in ignored `scratch/blind-visual-discovery/`.
- **Mixed-corpus scale:** At 190 MiB, native FTS5 was searchable in 1.20 s. Full OCR and BGE were ready in 6 min 25 s and peak process RSS was 375 MiB. OCR + BGE found all supporting locations for 19/22 questions within six at a warm median of 15.7 ms, with 208/208 candidate locators valid. At 0.931 GB, the native-only pass was searchable in 9.77 s. Full enrichment at that size is projected at about 30 min for this mix. Raw evidence is in ignored `scratch/document-scale/`.
- Detailed methods and raw results remain local in ignored `scratch/architecture-review.md`, `scratch/ingest-feasibility/`, and `scratch/durability-feasibility/`.

## Next work and blockers

- **Next:** run one physical laptop test of the voice page in Windows Chrome or Edge, covering an answerable question and an abstention. Record the browser timings and confirm audible playback by ear. Then measure acoustic speech-end to first sound with a second recording device. Automated browser and localhost checks already pass.
- Qualify headless Pi microphone and speaker, boot supervision, network recovery, and direct dashboard access. Confirm the demo laptop, private LAN, and whether selected dataset excerpts may leave the device.
- Confirm the demo ingest window and required coverage. Qualification still needs representative demo inputs and host measurements, corpus-wide textless discovery, and arbitrary deck rendering.
- Connect voice and durable tasks after the CLI passes. GitHub execution stays optional.
