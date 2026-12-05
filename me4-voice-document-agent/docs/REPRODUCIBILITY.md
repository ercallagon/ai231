# Reproducible development and release checks

This guide separates the supported Pi installation from local development. Swift 1.3.23 is the published demonstration release, verified on Raspberry Pi 5 with Python 3.13.5 on aarch64. The release manifest records the tag, code revision, and bundle checksums. [Release manifest](../deploy/pi/release.json) Use the standard updater for published releases and use the rollback recorded in [STATUS.md](STATUS.md) if needed.

## Platform status

| Platform | Intended use | Evidence and current release status |
| --- | --- | --- |
| Raspberry Pi 5, 4 GB+, 64-bit Raspberry Pi OS or Debian 13, aarch64 | Full standalone runtime | Swift 1.3.23 passed selected checks for dashboard access, transcript-driven analytics, artifact delivery, and GitHub read-back. Timer expiry and physical voice metrics remain open. [Installed acceptance](EVALUATION.md#swift-1323-installed-acceptance) |
| Raspberry Pi 4, 4 GB+, 64-bit | Potential full runtime | Not tested. Qualify separately using `deploy/pi/ACCEPTANCE.md`. |
| Linux x86_64 | Development, tests, release build | The x86_64 Python lock and code paths are provided. Native Linux has not been separately hardware-qualified in the recorded evidence. |
| Windows with WSL2, Linux x86_64 | Development and tests | Tested in the established WSL2 environment. This repository does not contain that environment; an independent developer uses the pinned lock below. |
| macOS | Pure Python development | Expected for much of the pure-Python code; not tested. Native audio, GPIO and Pi system services are not covered. |
| Native Windows | Browser client only | The runtime and tests depend on POSIX facilities. Run development and tests inside WSL2. |

The browser dashboard has been exercised in Chromium on the recorded environments. Other browsers and platform-specific audio stacks are not qualified by that result.

## Install a development environment

From the parent `ai231` repository:

```bash
git clone --filter=blob:none --sparse https://github.com/ercallagon/ai231.git
cd ai231
git sparse-checkout set me4-voice-document-agent
git switch --detach me4-capability-rc-fb0f15d1e91b
cd me4-voice-document-agent
```

Create a virtual environment only for a new independent checkout. Maintainers with the established Python 3.13 environment should reuse it and set `PYTHONPATH` to this checkout's `src`; do not recreate it. The x86_64 lock includes pinned transitive runtime dependencies and hashes; pytest is separately pinned.

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r deploy/pi/requirements-x86_64.lock
.venv/bin/python -m pip install -r requirements-test.txt
```

The Pi ARM64 release dependencies are pinned separately in `deploy/pi/requirements-aarch64.lock`, including hashes. The top-level `requirements*.txt` files pin direct application dependencies. `deploy/pi/build_release.py` builds a wheel-only ARM64 bundle from that lock and verifies an offline install dry run. Optional system packages, models, MCP binaries and hardware are not Python dependencies; see `docs/SETUP.md` and `deploy/pi/UPGRADE.md`.

## Configure safely

For Pi installation, `swift setup` asks for required OpenRouter and Deepgram credentials with hidden input, offers optional Tavily and GitHub credentials, and stores credentials in owner-only files. Use `swift configure` to change them. Spotify OAuth and Home Assistant tokens are opt-in. The example files under `deploy/pi/` contain placeholders only.

For local development, keep overrides in ignored `configs/*.local.env` files with mode `0600`. Never commit credentials, private profile data, document contents or provider logs. Do not put secrets in command arguments. Tests use fixtures and local doubles and the network guard rejects non-loopback connections; do not provide production credentials to the test process.

## Prepare model assets

Model weights and OCR assets are not committed. The supported Pi setup downloads assets from pinned sources and verifies SHA-256 values listed by `deploy/pi/setup.py` and `deploy/pi/PI-ASSETS.sha256`. Tests that need local assets accept explicit `ME4_TEST_*` paths; absent optional assets cause those tests to skip. Do not use unverified mirrors or substitute files into a release.

The default embedding model is the pinned FP16 BGE artifact. The optional INT8 artifact is generated from that input by `deploy/pi/build_int8_bge.py` with the ONNX and ONNX Runtime versions documented in [UPGRADE.md](../deploy/pi/UPGRADE.md). Its provenance, installation path, index compatibility, measured results and remaining deployment checks are described in [STATUS.md](STATUS.md) and [LICENSING.md](LICENSING.md). Model terms must be reviewed before redistribution.

## Run and test

From the project directory:

```bash
PYTHONPATH=src .venv/bin/python -m pytest -q
```

On a maintainer checkout with an existing Python environment:

```bash
PROJECT_ROOT="$PWD"
PYTHON_ENV=/path/to/existing/python3.13/environment
PYTHONPATH="$PROJECT_ROOT/src" "$PYTHON_ENV/bin/python" -m pytest -q
```

The test suite is offline by design. Optional coverage is enabled with `ME4_TEST_GITHUB_MCP`, `ME4_TEST_CHROMIUM`, `ME4_TEST_TESSDATA`, `ME4_TEST_PI_ASSETS`, and the wake-word, Silero and echo-replay paths listed in [SETUP.md](SETUP.md). Record the exact commit, Python version, test counts, skips and egress-guard output. A passing software suite does not qualify physical audio, a live provider, the Pi deployment or the formal class benchmark.

For the Pi acceptance procedure, run `deploy/pi/ACCEPTANCE.md` on the specified hardware and record the results in the evidence format used by `docs/evidence/`. The official class evaluation is a distinct run described in [BENCHMARK.md](BENCHMARK.md); the full official class-v1 run remains open. Exploratory ViDoRe screens are not formal class benchmark results. See [EVALUATION.md](EVALUATION.md) for the current measured scope.

## Install, update and rollback on a Pi

The published installer uses the preserved `ai231` repository layout and the stable application directory `~/ai231/me4-voice-document-agent`:

```bash
mkdir -p ~/ai231/me4-voice-document-agent
cd ~/ai231/me4-voice-document-agent
curl -fsSL -o swift https://raw.githubusercontent.com/ercallagon/ai231/main/me4-voice-document-agent/deploy/pi/swift.py
chmod +x swift
./swift setup
swift start
```

`swift setup` installs the current published, checksum-verified release and required packages, prepares pinned model assets, prompts for configuration, and leaves Swift stopped. `swift start` is explicit. For later updates, `swift update` preserves configuration and data; `swift rollback` restores the previous installed release. Setup and update do not run the regression suite. The operator may inspect the candidate with the maintainer workflow, but this local candidate cannot be installed by the published updater.

Maintainer-level staging is defined in [UPGRADE.md](../deploy/pi/UPGRADE.md): build and verify the release bundle, run read-only `setup.py check` and `setup.py credentials`, then let the owner install and start. `setup.py rollback [BACKUP]` restores the saved configuration, services and SQLite state and leaves Swift stopped. Verify the exact backup and active data set before relying on rollback.

## Candidate evaluation and evidence labels

Use this order for a final evaluation:

1. Offline tests and static release-content/credential review at the exact candidate commit.
2. Reproducible code-only release bundle: two builds from the candidate and one build from a fresh sparse checkout; compare tarball SHA-256 and each file in `SHA256SUMS`.
3. Full ARM64 bundle and hash-locked offline install rehearsal when pinned build tooling and wheels are available.
4. Owner-operated Pi acceptance: cold ingest, source inventory, tables, cited answers, voice interruption, resource limits, restart durability, install and rollback.
5. Separately authorized live web, GitHub Pages and formal class-benchmark runs. Record provider spend and retain no sensitive raw material in Git.

Label every result as one of `offline`, `mock`, `WSL`, `live-laptop`, `Pi`, `Pi-replay`, `projection`, or `official-benchmark`. Include revision, hardware or fixture, sample size, procedure, latency definition, cost, and limitations. Do not pool changed rounds or treat a projection, mock, synthetic workbook or exploratory evaluation as a formal benchmark.

Current open gates and the exact rollback/publication decisions are tracked in [HANDOVER.md](HANDOVER.md), [FINAL-ACCEPTANCE.md](FINAL-ACCEPTANCE.md), and [CONSOLIDATED-RELEASE-PLAN.md](CONSOLIDATED-RELEASE-PLAN.md). No gate is marked passed by this guide.
