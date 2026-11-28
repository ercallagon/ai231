# Baseline 3+ handover (2026-11-28; laptop only, nothing deployed)

## Release candidate

| Item | Value |
| --- | --- |
| Release commit | `e1bff4cbf355` on `codex/me4-baseline3-plus`, local tag `me4-baseline3-plus-rc-e1bff4cbf355` (not pushed) |
| Bundle | `scratch/baseline3-plus/release/swift-me4-e1bff4cbf355-aarch64.tar.gz` (0.6 MiB, code only) |
| Bundle SHA-256 | `271aefc71f94923256010bb23cb104f39ae2f7b795ebb536876483dcecde3f8a` |
| Applies on top of | the Pi's deployed Baseline 2 `57e7ecf065f2`, whose Python environment it reuses; requirements and lock are unchanged |
| Worktree | `~/worktrees/me4-baseline3-plus` (moved off the volatile `/tmp`) |
| Laptop qualification | the full suite with assets passed (335 passed, 1 skipped); the Pi gate set passed on x86 (250 passed, 1 skipped, 141 s, 378 MiB); evidence in `docs/STATUS.md` (Baseline 3+ section) |
| Preserved baselines | B1 `55f81e1`, B2 `57e7ecf065f2`, B3 candidate `803ec889517f` / `2dbbb5c` (branch `codex/me4-baseline3`); all are ancestors of the release |

Commits after `803ec889517f`:
- `2dbbb5c` Baseline 3 release record;
- `587edf2` first-party research;
- `4cb76c4` visual captions;
- `7ca51ac` empty-index start;
- `88d7eab` docs and placement check;
- `e1bff4c` Pi gate list.

## One-time Pi deployment (one session; follow `deploy/pi/UPGRADE.md`)

1. **Preconditions (read-only).**
   - The Pi is reachable.
   - `systemctl --user status me4-pi-lan me4-pi-lan-jobs` shows both services healthy on `57e7ecf065f2`.
   - No background task is unfinished.
   - Record the current import once: `upload.json`, `active.json` and the coverage reported by the dashboard. Do not wait for it to finish.
2. **Stage.** Copy the bundle and its `.sha256` to `~/swift-me4/`, verify the archive checksum, unpack it into `releases/e1bff4cbf355`, and run `sha256sum -c --quiet SHA256SUMS` there (UPGRADE.md step 1).
3. **Check.** Run `python3 ~/swift-me4/releases/e1bff4cbf355/deploy/pi/setup.py check`. It must report the existing environment as reusable. If it says the environment will be built, stop: a code-only bundle cannot build it, so build a full bundle instead (`build_release.py bundle e1bff4cbf355 OUT` without `--code-only`).
4. **Install.** Run `python3 ~/swift-me4/releases/e1bff4cbf355/deploy/pi/setup.py install`. It runs the steps below and automatically rolls back if the health check fails:
   - gate on preflight and the qualification tests;
   - stop the import scope at its checkpoint;
   - back up the configuration, databases, task checkpoints and upload pointers;
   - switch;
   - check health within 60 s.

   On first open, the existing index gets the additive side-table migration (0.2–0.9 s on the 1,553-file laptop index).
5. **Rollback, if needed.** Run `python3 ~/swift-me4/releases/e1bff4cbf355/deploy/pi/setup.py rollback` (UPGRADE.md step 4).

## Visual-caption configuration (optional, off by default)

Cloud captioning sends selected original images (full-page rasters, sparse vector figures, picture slides and photos) to OpenRouter's Gemini 3.1 Flash Lite. It uses zero data retention, denies data collection and sets a price cap. Enable it only for documents approved for cloud processing.

1. Add these settings to `~/.config/me4-voice/pi-lan.env` (`setup.py` keeps existing settings across installs):
   ```
   ME4_VISUAL_ANSWERS=1                  # answer visual questions from the original pixels
   ME4_VISUAL_CAPTION_BUDGET_USD=0.10    # per-ZIP caption ceiling; unset or below 0.005 disables captions
   ```
2. Run `systemctl --user restart me4-pi-lan`. The upload panel then shows "Make diagrams searchable with cloud vision … up to $0.10 per ZIP".
3. Tick the box for each upload that should be captioned. Without the tick, or without the budget, ingestion is purely Pi-native.
4. Captions are cached in the index by model and prompt recipe, content digest and locator. A re-upload, or the same files in a new ZIP, makes zero caption calls. Requests whose result is uncertain stay reserved against the budget and are never repeated. The upload record shows `visual.state`, `provider_calls`, `billed_usd` and `uncertain_requests`.

Laptop cost reference: 8 images cost $0.0052, and a two-page ZIP cost $0.0014.

## Remaining acceptance gates (Pi only; none verified)

| Gate | Procedure and pass criterion |
| --- | --- |
| Install and startup | `setup.py install` prints the rollback command. The gate tests pass under `MemoryMax=1536M`. HTTPS answers 401 unauthenticated. |
| Laptop-off operation | `deploy/pi/ACCEPTANCE.md` step 1a, with the laptop powered off. Only the Pi's services run Swift, outbound traffic goes only to the providers, and the system starts empty with uploads enabled and survives a restart. No ordinary turn, upload or restart may need the laptop, a laptop-built index or a package. |
| Unfamiliar cold ingestion | Use a fresh ZIP that has never been indexed and has no `.swift-index.sqlite` package. Upload it from a phone or laptop browser. Record upload time separately from the following targets: inventory ≤ 60 s, first cited native answer ≤ 3 min, 95% native coverage ≤ 15 min. Record OCR and BGE throughput separately, and record dashboard poll latency during the import. Then repeat with the visual box ticked on a ZIP containing textless diagrams: the visual question is answered from the original pixels, with a cited page, within the per-ZIP budget, and a second upload of the same ZIP makes zero caption calls. |
| Large corpus | Reuse the 668 MiB, 1,553-file archive already on the Pi. Do not re-transfer it. Apply the same three targets, and report CPU, RAM, pressure and import-scope memory against the 1.21 GiB laptop peak. |
| Persistence and reuse | Restart both services mid-enrichment: committed native, OCR and caption work is kept. A duplicate upload reopens the index. Import of an optional knowledge package matches native retrieval. |
| Research and agents | One explicit first-party question is answered from the publisher's domain, or abstains with `first_party_unverified`. Exercise the combined route, an official GitHub MCP read, and publication approval and rejection. |
| Voice (physical) | Wakeword, AEC, barge-in, Smart Turn and latency are measured in the room (ACCEPTANCE.md step 3). |

## Provider budget state

Baseline 3+ used $0.0292 of $0.12 on OpenRouter and 2 of 16 Tavily credits, with no Deepgram. The detailed log is `scratch/baseline3-plus/provider-usage.jsonl`, plus the dashboard smoke rows in `visual-dashboard.jsonl`. Any further spend needs a new authorization for the Pi session.
