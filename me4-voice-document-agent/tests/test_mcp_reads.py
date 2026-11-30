"""Read-only GitHub MCP tools for the conversation agent (LangChain's MCP adapter on the official github-mcp-server
v2.1.0), against the fake GitHub API on loopback. Offline: no real GitHub, provider or network is touched."""

import asyncio
import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from github_doubles import TOKEN, FakeGitHub  # noqa: E402

LANGCHAIN = importlib.util.find_spec("langchain") is not None
OFFICIAL_MCP = os.environ.get("ME4_TEST_GITHUB_MCP", "")
README = "Tide clock. The next high tide is at 06:40 and the low tide at 12:55."


def tool(name, read_only):
    return SimpleNamespace(name=name, metadata={"mcp": {"tool": {"annotations": {"read_only_hint": read_only}}}})


@unittest.skipUnless(LANGCHAIN, "LangChain is not installed in this environment")
class AllowlistTests(unittest.TestCase):
    def test_only_allowlisted_tools_the_server_marks_read_only_are_offered(self):
        from me4_voice import mcp_reads

        offered = mcp_reads.usable([tool("get_file_contents", True), tool("push_files", True),
                                    tool("list_commits", False), tool("get_me", True), tool("delete_file", None)])
        self.assertEqual(sorted(offered), ["get_file_contents", "get_me"])

    def test_the_official_server_is_connected_with_the_classic_handshake(self):
        from me4_voice import mcp_reads

        # The server never answers fastmcp's default server/discover probe; on the Pi that probe timed out and the
        # fallback initialize failed, leaving the conversation without GitHub reads.
        self.assertEqual(mcp_reads.Reads("/bin/true stdio", "token").client().mode, "legacy")


@unittest.skipUnless(LANGCHAIN and OFFICIAL_MCP and Path(OFFICIAL_MCP).exists(),
                     "LangChain or the official github-mcp-server binary is not available")
class OfficialServerReadsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from me4_voice import github as gh, mcp_reads

        self.fake = FakeGitHub()
        self.addCleanup(self.fake.close)
        api = self.fake.url + "/api/v3"  # the Enterprise Server layout the binary uses
        self.fake.route("POST", "/user/repos", None, {"name": "tide-clock", "auto_init": True})
        gh.GitHub(TOKEN, api=api, mcp_command="").push_files(
            "swift-test", "tide-clock", "main", [{"path": "README.md", "content": README}], "seed")
        self.reads = mcp_reads.Reads(f"{OFFICIAL_MCP} stdio", TOKEN, api)
        self.session = self.reads.lifecycle(None)
        await anext(self.session)
        self.addAsyncCleanup(self.close)
        for _ in range(400):
            if self.reads.tools or self.reads.error:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(sorted(self.reads.tools), sorted(mcp_reads.ALLOW), self.reads.error)

    async def close(self):
        with self.assertRaises(StopAsyncIteration):
            await anext(self.session)

    def loop(self, script):
        from me4_voice import agent_loop
        from test_agent_loop import LoopTests

        case = LoopTests("test_composes_documents_web_and_exact_arithmetic_with_every_figure_verified")
        case.setUp()
        self.addCleanup(case.doCleanups)
        return agent_loop.Loop(case.db, web=True, request_tools=script, reads=self.reads)

    def reads_of(self, suffix):
        return [path for method, path, *_ in self.fake.log if method == "GET" and suffix in path]

    async def test_the_agent_reads_a_repository_file_and_cites_it(self):
        from time import monotonic
        from unittest.mock import patch
        from me4_voice import agent
        from test_agent_turn import route
        from test_agent_loop import Script, call

        script = Script([call("get_file_contents", owner="swift-test", repo="tide-clock", path="README.md")],
                        "The next high tide is at 06:40.")
        db = self.loop(script).db_path
        start = monotonic()
        with patch.object(agent.openrouter, "request_completion", return_value=(route("agent"), 1)) as router, \
                patch.object(agent.openrouter, "request_tools", side_effect=script):
            result = await asyncio.to_thread(agent.turn, db, "When is the next high tide in my "
                                             "tide-clock repository's README?", reads=self.reads, web=False)
        self.assertEqual(result["route"], "agent")
        self.assertEqual((result["status"], result["answer"]), ("answered", "The next high tide is at 06:40."), result)
        [source] = result["sources"]
        self.assertEqual(source["url"], "https://github.com/swift-test/tide-clock/blob/HEAD/README.md")
        self.assertRegex(source["locator"], r"^README\.md \(Git blob [a-f0-9]{40}\)$")
        self.assertEqual([t["name"] for t in result["tools"]], ["get_file_contents"])
        self.assertTrue(self.reads_of("/contents/README.md"), "read through the official server")
        self.assertIn("06:40", str(script.tool_outputs()))
        print(f"MCP file read turn: {round((monotonic() - start) * 1000)} ms, "
              f"{router.call_count + len(script.seen)} scripted model calls, one official MCP read")

    async def test_a_github_query_never_carries_a_document_only_figure(self):
        from me4_voice import harness
        from test_agent_loop import Script, call

        script = Script([call("search_documents", query="travel policy mileage rate")],
                        [call("search_repositories", query="mileage 0.65 calculator")],
                        "I couldn't search GitHub with that detail.")
        result = await asyncio.to_thread(harness.run, self.loop(script), "Find a GitHub project for our mileage rate")
        refused = script.tool_outputs()[-1]
        self.assertIn("private document detail", refused["error"])
        self.assertEqual(self.reads_of("/search/"), [], "nothing was sent to GitHub")
        self.assertEqual(result["tools"][-1], {"name": "search_repositories", "ok": False})


if __name__ == "__main__":
    unittest.main()
