# WSL development runtime handoff

Use the existing Python 3.13 environment and the selected worktree's source. The
qualified environment is in the main worktree; it can run another worktree by
setting `PYTHONPATH`:

```bash
ROOT=/home/ej/worktrees/me4-overnight/me4-voice-document-agent
VENV=/home/ej/worktrees/me4-main/me4-voice-document-agent/.venv
PYTHONPATH="$ROOT/src" "$VENV/bin/python" -m me4_voice.voice_server \
  --db "$ROOT/data/documents.sqlite" \
  --jobs-db "$ROOT/data/jobs.sqlite" \
  --host 127.0.0.1 --port 8765 --start-mode text
```

The document index must already exist. Run the durable worker in a second
terminal with the same interpreter and source:

```bash
ROOT=/home/ej/worktrees/me4-overnight/me4-voice-document-agent
VENV=/home/ej/worktrees/me4-main/me4-voice-document-agent/.venv
PYTHONPATH="$ROOT/src" "$VENV/bin/python" -m me4_voice.jobs worker \
  --db "$ROOT/data/jobs.sqlite" worker
```

The actual credential files are kept in the primary WSL checkout at
`/home/ej/ai231/me4-voice-document-agent/configs/`. Do not copy, print, or
source them. Set `ME4_GITHUB_ENV_FILE` to that checkout's
`configs/github.local.env`; for model calls, the process must receive
`ME4_OPENROUTER_API_KEY` from the existing owner-only
`configs/openrouter.local.env`. Use a small launcher that validates owner-only
file permissions and reads only those named variables into the child process
environment; never put values in command arguments or logs. Swift's GitHub MCP
binary is the existing
`/home/ej/ai231/me4-voice-document-agent/scratch/github-mcp/v2.1.0/github-mcp-server`.

This arrangement reuses the current runtime and provider credentials. It does
not install packages or create another environment. Start the dashboard and
worker only after the existing index, GitHub MCP path, credential loader, and
provider-spend ledger are ready. Stop both processes when the task finishes.

The existing Chromium test setup is under the primary checkout's
`scratch/voice-browser/`. Its `.venv/bin/python` runs the Playwright scripts
with `browsers/chromium-1248/chrome-linux64/chrome`. The pytest Chromium
checks use `ME4_TEST_CHROMIUM` pointing to
`browsers/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell`
in the same directory. Use a temporary browser profile and loopback fixture.
