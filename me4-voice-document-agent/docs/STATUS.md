# Submission checkpoint

Swift ME4 runs as an authenticated LAN dashboard on a headless Raspberry Pi 5. The submitted workflow covers browser ZIP intake, progressive document search, cited answers, browser-controlled Pi USB voice, web research, and durable task status. The last deployed implementation checkpoint is `16da5e5`. The submission checkpoint adds setup files and documentation for reproducing that deployment.

| Verified workflow | Result |
| --- | --- |
| Pi boot and LAN | HTTPS returned after a real reboot. The dashboard and jobs worker became active at 8.36 s into boot. |
| Pi USB voice | A laptop browser sent Start and Stop without audio frames. Swift returned 73 seconds with Harbor handbook PDF page 2, and the user heard the full reply from the Pi. First reply PCM arrived 4.32 s after Stop. |
| Browser ZIP upload | A 2.69 MiB synthetic archive became searchable in 3.23 s. Swift verified and cited Solstice procedure PDF page 2 while OCR was pending. An invalid ZIP preserved the earlier corpus, and a forced restart resumed the same accepted upload. |
| Progressive scale | A 190 MiB Pi archive fixture produced its first verified citation in 1.81 s after ingest start. The run finished in 7 min 19 s with a forced restart and preserved committed native and OCR work. |
| Polished dashboard | Chromium verified desktop and mobile layout, source citations, tasks, and Pi Start/Stop. A simulated service restart reconnected without replaying the interrupted turn. |
| Web research | Prior live Tavily qualification returned verified quotes on two scoped questions and abstained on a missing fact. The Pi worker uses the same SQLite job state and retry rules. |

## Shared agent turn

- The browser composer and finalized Pi transcripts share automatic dispatch. Eight frozen offline cases verified routing, provider dispatch, known answers, a missing fact, and a document follow-up. The tests used real FTS5 and citation verification with simulated providers and audio. Fifty focused regressions passed. Local Chromium displayed both citation types and carried follow-up context in the composer.
- One live synthetic combined turn returned the beacon's 41-second delay from `Lumen handbook.md` line 3 and Python 3.14.0's October 7, 2025 release date from the cited web page. Total time was 6.90 s, including 1.92 s routing, 2.78 s Tavily, and 2.17 s quote selection. Two earlier routes chose the correct source types but failed the copied-query validation. Numbered user-text clauses resolved that failure. Total usage was four OpenRouter calls ($0.004433) and one Tavily credit.
- Follow-ups carry one prior question in the open dashboard. Persistent context, broader live routing accuracy, and Pi performance with the coordinator remain unqualified. The deployed Pi checkpoint was outside this test.

The professor's archive remains unknown. Rehearse boot through browser upload and citation using a representative demo-size archive and check whether the submission requires DOCX or XLSX support. Those formats are currently skipped. CSV is retained for separate calculations. The “Hey Swift” wakeword remains open.

[Pi setup](../deploy/pi/README-lan.md) · [ZIP intake](ZIP-INTAKE.md) · [Architecture decisions](DECISIONS.md)
