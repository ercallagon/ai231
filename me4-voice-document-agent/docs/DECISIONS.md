# Swift ME4 decisions

| Decision | Evidence and when to revisit |
| --- | --- |
| Pi voice and laptop backend | Selected architecture, not a deployed result. Keep corpus processing and task execution off the 4 GB Pi. Revisit if the demo rules exclude a laptop or private LAN. |
| FTS5, DuckDB, PyMuPDF, and python-pptx | Selected from a local mixed-format trial. Index native text first and enrich with PDF tables or visual evidence as needed. The table-enabled path preserved structured table locators; native-only was faster. Test OCR or slide conversion when coverage requires it. Compare Qdrant only if representative held-out retrieval misses justify it. |
| One supervised SQLite job worker | Both SQLite and DBOS passed the same crash and uncertain-effect cases. SQLite recovered faster with fewer dependencies. Keep durable job IDs and explicit checkpoints. Persist intent before remote writes and reconcile uncertain outcomes before retrying. Revisit DBOS if workflow complexity or multiple executors justify it. |
| OpenRouter API; model pending | ME3's primary reasoning configuration uses OpenRouter with GPT-OSS-120B. Evaluate GPT-5.4 Mini and Gemini 3.1 Flash Lite through OpenRouter for cited text and image QA. Use GPT-OSS-120B as the text control. Choose from measured results. |
| Boot supervision and direct dashboard | Plan systemd services for Pi audio and laptop execution, with separate liveness and readiness and bounded reconnects. Keep noVNC and SSH tunnels outside the demo path. Qualify on the target hardware before claiming live readiness. |
