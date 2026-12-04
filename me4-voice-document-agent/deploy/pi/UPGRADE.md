# One-time Pi setup and upgrade (idempotent, reversible)

> **Ordinary installations use the `swift` command:** `swift update` and `swift rollback` ([SETUP.md](../../docs/SETUP.md#updating)). This file is the maintainer's manual procedure behind them: release bundles, `setup.py` subcommands and the publishing of `release.json`.

Swift runs on the Pi as two user services: `me4-pi-lan` (the dashboard and voice) and `me4-pi-lan-jobs` (the worker). `deploy/pi/setup.py` moves them to an approved commit in one command. It:
- builds or reuses a pinned Python environment, offline, from the release bundle's own wheels;
- moves every credential to permanent owner-only files under `~/ai231/me4-voice-document-agent/var/config/`;
- rewrites the systemd references;
- runs preflight (configuration, credentials, models, imports) before anything is switched; the ARM64 regression tests run only with `--run-tests`, a developer check;
- stops the current ingestion scope at its durable checkpoint and backs up the configuration, databases and current upload pointers before switching;
- never enables or starts Swift: it stays stopped until `setup.py start` (or `install --start`, which rolls back automatically if the health check fails).

Running it again at the same commit changes nothing. Day-to-day `start`, `stop`, `status`, `restart` and the boot opt-in are in [SETUP.md](../../docs/SETUP.md#operation).

**Needs:** deployment authorization, no voice session in progress, and no unfinished background task (install refuses while any task is queued, running, waiting for approval or interrupted). The script runs as the account that owns the services, never root; `sudo` is used only to install missing Raspberry Pi OS packages. Nothing in this procedure pushes to Git or publishes anything.

## Layout after setup

| Path | Holds |
|---|---|
| `~/ai231/me4-voice-document-agent/var/runtime/releases/REV/` | the approved code (`src`, `tests`, `deploy`, requirements), its `wheels/`, `SHA256SUMS` and a `RELEASE` marker |
| `~/ai231/me4-voice-document-agent/var/runtime/venvs/<hash>/` | the Python environment, keyed by the requirement files, the platform lock and Python version; `freeze.txt` records it |
| `~/ai231/me4-voice-document-agent/var/runtime/backups/<time>-before-REV/` | the previous `pi-lan.env`, unit files, drop-ins and consistent database copies (owner-only); `latest` points to the newest |
| `~/ai231/me4-voice-document-agent/var/runtime/bin/github-mcp-server-2.1.0` | the official GitHub MCP server, when installed |
| `~/ai231/me4-voice-document-agent/var/config/pi-lan.env` | non-secret settings only |
| `~/ai231/me4-voice-document-agent/var/config/credentials/*.env` | one owner-only file per provider: `voice` (dashboard token), `deepgram`, `openrouter`, optional `tavily` and `github`, and `other` for any other secret setting found in `pi-lan.env` |
| `~/ai231/me4-voice-document-agent/var/config/tls/` | the dashboard's existing TLS certificate and key, copied unchanged, so browsers keep trusting them |
| `~/.config/systemd/user/me4-pi-lan*.service.d/swift-credentials.conf` | the only drop-ins: each service loads just the credential files it uses (the worker gets no Deepgram key or dashboard token); with `ME4_PI_ECHO_CANCEL=1` the dashboard's also pulls in the echo canceller |
| `~/.config/systemd/user/me4.target` | Swift as a whole. `start` and `stop` act on it; `boot on` enables it. The service units have no `[Install]` section, so nothing else can start them at boot |

Databases, uploads, models and logs stay where `pi-lan.env` already points; `check` names any that are still in a scratch folder. Setup copies credentials from the places the services read them today, without printing them, and leaves the originals in place. That includes the dashboard token in the old code folder's `configs/voice.local.env`, which a plain move to `releases/REV` would have lost, so the dashboard would have refused to start.

## 1. Stage the approved release (services keep running)

**From GitHub (the default).** GitHub is the source of truth: the Pi deploys only a commit that has been pushed and tagged, and the bundle is built on the Pi from that tag. Nothing is copied from the laptop. The repository is public, so no GitHub credential is needed. This needs git on the Pi and applies to code-only releases, where the requirements are unchanged since the deployed commit:

```bash
TAG=<approved tag, e.g. me4-bench-readiness-rc-REV>; DEPLOYED=<12-character commit the Pi runs now>
EXPECT=<SHA-256 of the approved bundle, recorded with the approval>
cd ~/ai231/me4-voice-document-agent/var/runtime
test -d src/.git || git clone --filter=blob:none --no-checkout https://github.com/ercallagon/ai231.git src
cd src && git sparse-checkout set --no-cone /me4-voice-document-agent/
git fetch --filter=blob:none origin tag "$TAG" && git -c advice.detachedHead=false checkout --detach "$TAG"
REV=$(git rev-parse --short=12 HEAD); OUT=$(mktemp -d ~/ai231/me4-voice-document-agent/var/runtime/staging.XXXXXX)
(umask 022; python3 -I me4-voice-document-agent/deploy/pi/build_release.py bundle HEAD "$OUT" --code-only "$DEPLOYED")
echo "$EXPECT  $OUT/swift-me4-$REV-aarch64.tar.gz" | sha256sum -c
test ! -e ../releases/$REV; mkdir -p ../releases; tar -x -C ../releases -f "$OUT/swift-me4-$REV-aarch64.tar.gz"
(cd ../releases/$REV && sha256sum -c --quiet SHA256SUMS)
```

The bundle is reproducible: the same commit gives the same bytes, so a matching SHA-256 proves the Pi runs exactly the published revision. If only the `.tar.gz` digest differs (a different gzip build), compare the release's `SHA256SUMS` with the approved bundle's instead. Identical files mean identical code. After the install, `~/ai231/me4-voice-document-agent/var/runtime/releases/$REV/RELEASE` and the services' `PYTHONPATH` name the same commit as `git rev-parse HEAD` on the tag.

**From the laptop (fallback).** Use this for a full bundle with new wheels, or when the Pi cannot reach GitHub. The bundle must still be built from a pushed, tagged commit. On the laptop, build the standalone bundle of the approved commit (network to PyPI is needed here only):

```bash
cd ~/ai231/me4-voice-document-agent
UV=/path/to/uv python3 deploy/pi/build_release.py bundle <approved-commit> ~/swift-release
```

It writes `swift-me4-REV-aarch64.tar.gz` and its `.sha256`. The bundle holds the commit's `src`, `tests`, `deploy` and requirement files, plus `wheels/` with every package in `deploy/pi/requirements-aarch64.lock` (140 wheels, about 252 MiB). It checks every wheel against the lock's hashes, rebuilds docopt's pure-Python wheel reproducibly from its hashed sdist, and rehearses the Pi's offline install (`pip install --dry-run --no-index` for aarch64/cp313). Then copy it and unpack it as the release:

```bash
REV=<the 12-character commit the bundle names>
scp ~/swift-release/swift-me4-$REV-aarch64.tar.gz* USER@PI:swift-me4/
ssh USER@PI "set -eu; cd ~/ai231/me4-voice-document-agent/var/runtime; sha256sum -c swift-me4-$REV-aarch64.tar.gz.sha256; test ! -e releases/$REV;
    mkdir -p releases; tar -x -C releases -f swift-me4-$REV-aarch64.tar.gz; cd releases/$REV; sha256sum -c --quiet SHA256SUMS"
```

**Application-only fixes (code-only bundle).** When the requirement files and lock are unchanged since a release the Pi already runs, add `--code-only <deployed-commit>`. The bundle then omits `wheels/` (0.6 MiB instead of about 252 MiB) and the builder refuses if any requirement file changed. On the Pi, `setup.py install` reuses the complete environment for the same requirements and Python. If that environment is missing, it stops and changes nothing; build a full bundle in that case. Everything else is unchanged: checksums, preflight, the full qualification gate, backup, health check and rollback.

Batch validated fixes, then deploy once. Run focused laptop tests, commit each validated fix and build one bundle of the final commit. Each install runs the 2.5–8 min Pi qualification gate, so one install per batch replaces one per fix (Baseline 2 spent about 38 of 85 minutes in four installs).

Keep enough storage for SQLite backups of both the active and in-progress imports. Uploaded archives and extracted originals stay in place. Rollback restores the saved pointers and their indexes and keeps the replaced copies under `uploads-after-switch-*` in the backup directory.

Ordinary browser uploads require no prepared index. For an optional knowledge package, use `python -m me4_voice --db INDEX package PACKAGE.sqlite` on an operator-controlled machine. Put a copy in the ZIP root as `.swift-index.sqlite`. The Pi applies it only if `ME4_TRUSTED_KNOWLEDGE_SHA256` matches the SHA-256 of the exact package bytes you approved separately. Set it in the protected service configuration before uploading, or use `--set ME4_TRUSTED_KNOWLEDGE_SHA256=...` during the planned install. Unapproved packages are ignored, and the Pi always publishes native evidence from the original files. Trusted local CLI use can provide `--seed` directly. The package checks the extraction recipe version and hashes of the BGE and Tesseract assets. Dependency locks pin the parser libraries separately. Visual hints in a package are used for retrieval only, with original digests and page or slide positions checked during import.

Optional, for GitHub publishing: download the official server archive on the laptop and check it against the v2.1.0 release checksum, then copy it to the Pi. Setup verifies the same checksum again before installing it.

```bash
curl -fsSLO --proto =https https://github.com/github/github-mcp-server/releases/download/v2.1.0/github-mcp-server_Linux_arm64.tar.gz
echo "34d5a268f65cd1e9b7107fa976f3571ccd575f9df00cec489fec79a039923a22  github-mcp-server_Linux_arm64.tar.gz" | sha256sum -c
scp github-mcp-server_Linux_arm64.tar.gz USER@PI:swift-me4/
```

## 2. Check (read-only)

```bash
python3 ~/ai231/me4-voice-document-agent/var/runtime/releases/REV/deploy/pi/setup.py check
```

This prints:
- the missing system packages (`python3-venv`, `chromium`, `python3-gpiozero`, `python3-lgpio`);
- whether the Python environment exists;
- where each credential will be collected from, or that it is missing;
- the TLS files and drop-ins that will be replaced.

It changes nothing.

## 3. Install

```bash
python3 ~/ai231/me4-voice-document-agent/var/runtime/releases/REV/deploy/pi/setup.py install \
  [--add-credential tavily github] [--github-mcp-archive ~/ai231/me4-voice-document-agent/var/runtime/github-mcp-server_Linux_arm64.tar.gz]
```

`--add-credential` asks, with input hidden, for any listed credential that isn't found. Press Enter to skip an optional one. Required credentials that can't be found stop the run before any change.

The run, in order:
1. Refuses, before any change, while a background task is unfinished. Installs missing system packages, then builds the environment from the release's `wheels/` only (`--no-index --only-binary :all: --require-hashes` against `deploy/pi/requirements-aarch64.lock`). No Python package is downloaded on the Pi. The environment is reused afterwards.
2. Collects credentials, then writes `pi-lan.env.REV`, the new non-secret settings:
   - `ME4_PYTHON` and `PYTHONPATH` point at the release;
   - the TLS paths point at `~/ai231/me4-voice-document-agent/var/config/tls/`;
   - `ME4_DEVICE_DB=~/ai231/me4-voice-document-agent/var/runtime/data/devices.sqlite`, if unset;
   - `ME4_CHROMIUM=/usr/bin/chromium`;
   - `ME4_GITHUB_MCP_COMMAND`, if the MCP server is installed.
3. **Gates on preflight and the qualification tests.** Preflight must print `Ready.`, and the `qualification-tests.txt` modules must pass under the worker's own limits, `TasksMax=256` and `MemoryMax=1536M`. On failure it prints `Not switched`; the running services are untouched.
4. Stops a running Swift (it says so) and takes the backup.
5. Installs the new env file, units, `me4.target` and drop-ins, and runs `daemon-reload`. It enables nothing and starts nothing. A boot start that an earlier release enabled for the services is removed; the owner's own `boot on` (an enabled `me4.target`) is kept.
6. Prints "installed and stopped", the boot setting and the rollback command.

With `--start`, it then starts Swift and checks health within 60 s: both services active (the dashboard only after its warm start), the dashboard answering `401` at `https://localhost:8765/` (up and refusing unauthenticated use), and no traceback in the journal. On failure it rolls back automatically, restarting the previous release only if it was running before the install.

### Optional: the INT8 embedding model

The default stays the FP16 BGE file. To make new indexes with the faster INT8 file:

1. On a build machine with `onnx==1.23.2` and `onnxruntime==1.32.0`, run `python deploy/pi/build_int8_bge.py <data/models/bge/model_optimized.onnx> bge-int8.onnx`. It writes only the pinned result.
2. Copy the file to the Pi and add `--int8-model <file>` to the `install` command. Setup verifies it, creates `var/runtime/data/models/bge-int8` beside the FP16 folder and points `ME4_BGE_MODEL` at it.

Existing indexes are not converted. Each index records its model and is searched with that model, from either folder. New uploads embed with INT8; they do not reuse vectors or OCR from an FP16 index, so the first upload is a full cold import. A rollback restores the old settings. An older release cannot search an INT8 index, so re-activate an FP16 upload after rolling back past this release.

## 4. Rollback

```bash
python3 ~/ai231/me4-voice-document-agent/var/runtime/releases/REV/deploy/pi/setup.py rollback [~/ai231/me4-voice-document-agent/var/runtime/backups/<time>-before-REV] [--discard-tasks] [--start]
```

Without an argument, the latest backup is used. A manual rollback refuses while a background task is unfinished, because the restored task database would drop it; finish or cancel it, or pass `--discard-tasks`. Rollback:
- stops Swift (both services, the echo canceller and any import scope);
- restores the previous `pi-lan.env`, unit files and drop-ins exactly;
- restores the databases, including LangGraph's task checkpoints (`<jobs>.checkpoints.sqlite`), removing their `-wal`/`-shm` files. Checkpoints written only by the newer release are moved into the backup folder (`checkpoints-set-aside.sqlite`), never resumed by the older code;
- reloads systemd and leaves Swift stopped. With `--start`, it restarts the services that were running before the install. Rollback never enables a boot start.

The collected credential files and the release stay in place, unused by the old configuration. Run rollback from the release you installed, or from any later one.

## 5. After a passing acceptance

Once the demo acceptance (step 6 below) passes, the owner can remove, at their discretion:
- the original scratch copies of the credentials;
- the superseded staging folders under `scratch/upgrade-preflight/`.

Keep the backup until the next release is accepted.

## 6. Demo acceptance (about 15 minutes)

Run this at `https://<pi>:8765/` in one browser conversation. Record PASS or FAIL with the time for each step. Any FAIL means rollback (step 4).

The steps leave only these traces, all removed by rollback: new turns, one local site task, the restored device state, and an uploaded corpus (the previous index stays available).

1. **System view.** The Documents, Voice, Background worker, Devices and Provider spend cards show their expected state. Note the spend card's turns and dollars for today.
2. **Unfamiliar documents.** Upload a ZIP the agent has never seen: PDF, PPTX, DOCX, XLSX or CSV, one photo, and one corrupt file.
   - Every file reports its status, and the corrupt one fails alone.
   - Ask one fact. The answer cites a file and location.
   - Ask a follow-up that uses "it" or "those" ("And what tools does it need?"). It resolves from the earlier turn and cites again.
3. **Exact calculation.** "What is the total of <column> for <value>?" The answer gives the exact figure and cites the sheet, rows and column.
4. **Fresh research** (with the Tavily key). "What's the latest news on <current topic>?"
   - The spoken and dashboard citations carry a date.
   - If the newest source is old, Swift says how old.
   - Ask "And what about <related item>?" as a follow-up.
   - Without a key, Swift must say web research isn't configured, and must not answer from memory.
5. **Mixed answer** (with the key). "Compare <fact from the documents> with the current <public standard>." The answer has one document citation and one dated web citation.
   - **Composite.** "How much more is <the public figure> than our <document figure>?" The answer states the computed difference, says it in plain speech with one Swift citation line, and the turn shows the tools it used (document search, web research, calculate).
   - Provider spend for today has risen by the turns just asked, with a per-turn cost on each answer.
6. **Natural conversation.** Say "never mind" in the middle: nothing is cancelled. Then "What can you do?": a short direct answer with no citations.
7. **Task continuity.**
   - "Build a one-page <topic> site with a <button> that <does something>." Swift starts it without claiming success.
   - "Also make the heading bigger." The change waits behind the build.
   - "What's running?" names both tasks truthfully.
   - Run `systemctl --user restart me4-pi-lan-jobs` (the worker alone) during the build, then reload the dashboard. The tasks show interrupted or resumed. "Continue the last task" resumes with finished steps reused.
   - "What did you finish?" names the site with its behaviour-check count, and says it is not published.
8. **Restart durability.** Run `setup.py restart` and reload. The conversation, the tasks, and any reminder or light state are still shown.
9. **Voice** (only if a voice session is separately authorized). Say "Hey Swift" once, ask one document question, then interrupt the reply. Record the time to silence and check the task list is unchanged.

**Pass:** steps 1–3 and 6–8 pass, plus 4–5 when the key is configured. Step 9 is separate hardware evidence. Mock and offline results never count toward this acceptance.

## Publishing a release for `swift update`

`./swift setup` and `swift update` install the release that `deploy/pi/release.json` on `main` names. After tagging a release and building it reproducibly (twice locally, once from a fresh clone):
1. Build the code-only bundle, `bundle TAG OUT --code-only DEPLOYED`, and the full bundle, `bundle TAG OUT` (with uv). Record both SHA-256 values.
2. Commit `release.json` on `main` with `version`, `tag`, `commit` (40 hex), `code_only_on`, `code_sha256` and `full_sha256`, then push.

A Pi whose Python environment already matches the release's requirements builds the code-only bundle, and any other Pi builds the full bundle with a pinned uv. Either way the bundle must match its published checksum, and every file must match `SHA256SUMS`, before anything is placed.
