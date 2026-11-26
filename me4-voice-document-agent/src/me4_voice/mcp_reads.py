"""Read-only GitHub tools for the conversation agent, discovered from the official GitHub MCP server through
LangChain's MCP adapter (langchain.mcp.MCPAdapter on FastMCP).

Writes never happen in a conversation turn: they are durable, approved worker tasks (site_task). Three independent
checks keep this read-only: the server runs with --read-only and only the allowlisted --tools, the client keeps only
allowlisted names, and each tool must carry the MCP read_only_hint annotation. The dashboard process owns one MCP
session for its lifetime (the server spends seconds fetching token scopes at start); agent turns run in worker
threads and call the async tools on that session's event loop.
"""

import asyncio
import os
import shlex

from . import github

ALLOW = ("get_me", "get_file_contents", "list_commits", "search_repositories")
CALL_TIMEOUT_S = 20
MAX_TEXT = 6000


def read_only(tool):
    return bool((((tool.metadata or {}).get("mcp") or {}).get("tool") or {}).get("annotations", {}).get(
        "read_only_hint"))


def usable(tools):
    """Only allowlisted tools the server itself marks read-only, whatever else it offers."""
    return {tool.name: tool for tool in tools if tool.name in ALLOW and read_only(tool)}


def text_of(content):
    """The tool's text: text blocks and embedded text resources (file contents), joined."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, dict):
            parts.append(block.get("text") or (block.get("resource") or {}).get("text") or "")
    return "\n".join(p for p in parts if p)


class Reads:
    def __init__(self, command, token, api=None):
        self.command, self.token, self.api = shlex.split(command), token, api
        self.tools, self.loop, self.error = {}, None, None

    @classmethod
    def from_environment(cls):
        command, token = os.environ.get("ME4_GITHUB_MCP_COMMAND", ""), github.read_token()
        return cls(command, token, os.environ.get("ME4_GITHUB_API")) if command and token else None

    def client(self):
        """The handshake-era official server, connected with the classic initialize handshake as github.py does.
        Pi 2026-11-26: fastmcp's default "auto" mode probes server/discover first; the server never answers it, the
        probe times out at 10 s, and the fallback initialize then fails ("duplicate initialize"), so no reads."""
        from fastmcp import Client

        return Client(self.transport(), mode="legacy")

    def transport(self):
        from fastmcp.client.transports import StdioTransport

        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp"),
               "GITHUB_PERSONAL_ACCESS_TOKEN": self.token}
        if self.api and self.api.rstrip("/") != github.API:
            env["GITHUB_HOST"] = self.api.rstrip("/").removesuffix("/api/v3")
        return StdioTransport(command=self.command[0], args=[*self.command[1:], "--read-only", "--tools",
                                                             ",".join(ALLOW)], env=env)

    async def lifecycle(self, app):
        """aiohttp cleanup context: connect in the background (never delay startup), close at shutdown."""
        from langchain.mcp import MCPAdapter

        self.loop, ready = asyncio.get_running_loop(), asyncio.Event()
        stop = asyncio.Event()

        async def hold():
            try:
                async with MCPAdapter(self.client()) as adapter:
                    found = await adapter.list_tools()
                    self.tools = usable(found)
                    ready.set()
                    await stop.wait()
            except Exception as error:  # no reads in conversation; status names the error type, never a secret
                self.error = f"github_mcp_unavailable: {type(error).__name__}"
            finally:
                self.tools = {}
                ready.set()

        session = asyncio.create_task(hold())
        yield
        stop.set()
        await asyncio.gather(session, return_exceptions=True)

    def schemas(self):
        """OpenAI-style function schemas for the tools available now."""
        return [{"type": "function", "function": {"name": name, "description": tool.description,
                                                  "parameters": tool.args_schema}}
                for name, tool in self.tools.items()]

    def call(self, name, args):
        """Run one read from an agent worker thread on the session's loop; returns text (bounded)."""
        tool = self.tools.get(name)
        if tool is None:
            raise RuntimeError(f"The {name} tool is not available.")
        future = asyncio.run_coroutine_threadsafe(tool.ainvoke(args), self.loop)
        try:
            output = future.result(CALL_TIMEOUT_S)
        except TimeoutError:
            future.cancel()
            raise
        text = text_of(output)
        return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + " …(truncated)"

    def status(self):
        return {"configured": True, "tools": sorted(self.tools), "error": self.error}

