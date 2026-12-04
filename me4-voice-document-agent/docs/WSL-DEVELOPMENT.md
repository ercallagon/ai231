# WSL development runtime

Use Python 3.13 and the source checkout you intend to run. Reuse an existing
qualified environment when available; do not create another environment just
to switch worktrees. Set these paths for your own machine:

```bash
ROOT=/path/to/ai231/me4-voice-document-agent
VENV=/path/to/existing/python3.13/environment
PYTHONPATH="$ROOT/src" "$VENV/bin/python" -m me4_voice.voice_server \
  --db "$ROOT/data/documents.sqlite" \
  --jobs-db "$ROOT/data/jobs.sqlite" \
  --host 127.0.0.1 --port 8765 --start-mode text
```

The document index must already exist. Run the durable worker in a second
terminal with the same interpreter and source:

```bash
ROOT=/path/to/ai231/me4-voice-document-agent
VENV=/path/to/existing/python3.13/environment
PYTHONPATH="$ROOT/src" "$VENV/bin/python" -m me4_voice.jobs worker \
  --db "$ROOT/data/jobs.sqlite" worker
```

These commands are optional local application smoke checks. The offline test
suite does not require a provider key or document index:

```bash
PYTHONPATH="$ROOT/src" "$VENV/bin/python" -m pytest -q "$ROOT/tests"
```

For local provider-backed development, use your own owner-only credential
store or secret manager to populate the documented environment variables.
Never copy another developer's credential files, print or source arbitrary
environment files, or put values in command arguments, shell history or logs.
The Pi's supported credential setup uses hidden prompts through `swift setup`
and `swift configure`.

Configure optional GitHub MCP and Chromium assets by their documented
`ME4_TEST_*` or `ME4_GITHUB_MCP_COMMAND` paths. Keep downloaded binaries,
browser profiles, indexes and local logs under ignored `scratch/`. Use a
temporary browser profile and loopback fixtures. See
[REPRODUCIBILITY.md](REPRODUCIBILITY.md) for the independent development lock,
platform support matrix and evaluation steps.
