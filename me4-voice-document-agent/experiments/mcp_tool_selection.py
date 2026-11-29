"""Tool-schema size per agent turn: the official GitHub MCP server's whole catalog, Swift's read allowlist, and the
per-request selection Swift offers (mcp_reads.selected). Offline: the server talks to the loopback FakeGitHub.

usage (from the ME4 directory):
    PYTHONPATH=src python experiments/mcp_tool_selection.py path/to/github-mcp-server docs/evidence/mcp-tool-selection.json
"""

import asyncio
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from fastmcp import Client  # noqa: E402
from fastmcp.client.transports import StdioTransport  # noqa: E402
from github_doubles import FakeGitHub  # noqa: E402
from me4_voice import agent_loop, github, mcp_reads  # noqa: E402

QUESTIONS = ["What are my latest repositories?", "Show the README of octo/lib",
             "Which issues are open in octo/lib and why is the CI failing?",
             "Compare the architecture of octo/lib and octo/app", "What changed in the last release of octo/lib?",
             "Who maintains octo/lib and where is the parser implemented?"]


async def catalog(binary, url, toolsets):
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_" + "x" * 36,
           "GITHUB_HOST": url}
    async with Client(StdioTransport(command=binary, args=["stdio", "--toolsets", toolsets], env=env),
                      mode="legacy") as client:
        found = await client.list_tools()
    return {t.name: {"read_only": bool(t.annotations and t.annotations.read_only_hint),
                     "chars": len(json.dumps({"name": t.name, "description": t.description,
                                              "parameters": t.input_schema}))} for t in found}


def main():
    binary, out = sys.argv[1:3]
    fake = FakeGitHub()
    try:
        default, every = (asyncio.run(catalog(binary, fake.url, s)) for s in ("default", "all"))
    finally:
        fake.close()
    size = lambda names: sum(every[n]["chars"] for n in names if n in every)  # noqa: E731
    probe = subprocess.run([binary, "--version"], capture_output=True, text=True)
    version = re.search(r"\d+\.\d+\.\d+", probe.stdout + probe.stderr)
    rows = {
        "label": "offline measurement (official server against a loopback fake API; no model calls)",
        "server": f"github-mcp-server {version[0] if version else 'unknown'}",
        "official_default_tools": len(default), "official_all_tools": len(every),
        "official_all_read_only": sum(t["read_only"] for t in every.values()),
        "official_all_chars": size(every),
        "swift_core_tool_chars": sum(len(json.dumps(s)) for s in agent_loop.tool_schemas()),
        "swift_core_tools": len(agent_loop.tool_schemas()),
        "read_allowlist_tools": len(mcp_reads.ALLOW), "read_allowlist_chars": size(mcp_reads.ALLOW),
        "read_allowlist_missing_from_server": sorted(set(mcp_reads.ALLOW) - set(every)),
        "always_offered_tools": len(mcp_reads.CORE), "always_offered_chars": size(mcp_reads.CORE),
        "worker_write_tools": [t for t in github.MCP_TOOLS.split(",") if t not in mcp_reads.ALLOW],
        "per_question": {q: {"tools": len(mcp_reads.selected(q)), "chars": size(mcp_reads.selected(q))}
                         for q in QUESTIONS},
    }
    Path(out).write_text(json.dumps(rows, indent=1) + "\n")
    print(json.dumps(rows, indent=1))


main()
