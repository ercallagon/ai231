# Curated evidence

These small files are for grading and reproduction. Every number carries a label saying where it was measured:

| Label | Meaning |
| --- | --- |
| `pi` | Measured on the reference Raspberry Pi 5 (4 GB) |
| `pi_replay` | Real Pi room or echo-canceller recordings replayed through the code |
| `live` | Real providers called from the laptop (WSL2) |
| `offline` | Laptop with no provider calls: test doubles, stored vectors or recorded replies |
| `official_benchmark` | The class benchmark's official run (not run yet) |

| File | Contents |
| --- | --- |
| [results.json](results.json), [results.csv](results.csv) | Headline results for Baseline 2, 3 and 3+ and benchmark Rounds 1–5, plus voice, memory, latency and spend. Each row names the revision and the record in [STATUS.md](../STATUS.md) or [BENCHMARK.md](../BENCHMARK.md) that it comes from. |
| [history.json](history.json) | The release timeline from ME3 to the current candidate: each stage's commit or tag, bundle SHA-256, where it ran, and its record. The narrative is [HISTORY.md](../HISTORY.md). |
| [live-github-qualification.json](live-github-qualification.json) | The bounded live GitHub qualification (laptop, 2026-11-29): each step, the remote outcome read back from GitHub, latency and cost, and the defects it found. |
| [pi-live-batch1.json](pi-live-batch1.json) | Pi live acceptance batch 1 (Swift 1.2.0, 2026-11-29): ten spoken commands with transcript, route, spoken text, latency, cost, software outcome and what the owner physically confirmed. |
| [mcp-tool-selection.json](mcp-tool-selection.json) | Tool-schema size per turn: the official GitHub MCP server's 77 tools against Swift's per-request selection. Reproduce it with `PYTHONPATH=src python experiments/mcp_tool_selection.py <github-mcp-server> docs/evidence/mcp-tool-selection.json`. |

The raw run files (JSONL replies, logs, provider ledgers) stay in the project's ignored `scratch/` folder. They hold model replies quoting the test documents, and provider request records. The tables in STATUS and BENCHMARK cite them by name.

Not measured, and so not included:
- Raspberry Pi 4 figures.
- Pi figures for releases after Baseline 2, except the voice turns of live batch 1 (1.2.0).
- Physical LED and TM1637 display (the Pi runs the simulated device backend).
- Live GitHub Pages publication (the token lacked the Pages permission).
- Live Home Assistant and Spotify.
- The official class benchmark.
