"""Optional MCP services: validated config, standards clients over stdio and streamable HTTP, allowlisted tools
offered by request words, actions reported from the service's own outcome (offline doubles; no model)."""

import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from time import sleep
import unittest
from unittest.mock import patch

from me4_voice import agent, agent_loop, mcp_services
from test_agent_loop import Harnessed, Script


def call(tool, **arguments):
    return {"id": f"c-{tool}", "type": "function", "function": {"name": tool, "arguments": json.dumps(arguments)}}


DOUBLE = Path(__file__).resolve().parent / "mcp_service_double.py"
HOME_TOKEN = "home-token-" + "h" * 30


def config(**entry):
    return {"services": [{"name": "home", "label": "Home Assistant", "allow": ["HassTurnOn", "GetLiveContext"],
                          "actions": ["HassTurnOn"], "words": ["light", "lamp", "home"],
                          "about": "lights in the home"} | entry]}


class ConfigTests(unittest.TestCase):
    def write(self, value):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        self.addCleanup(os.unlink, tmp.name)
        json.dump(value, tmp)
        tmp.close()
        return tmp.name

    def test_an_absent_file_means_no_services_and_bad_entries_are_refused_by_name(self):
        self.assertEqual(mcp_services.load(environ={"ME4_MCP_SERVICES": "/nonexistent/x.json"}), [])
        bad = [({"url": "http://h/api/mcp", "command": ["x"]}, "either url"),
               ({"url": "ftp://h"}, r"http\(s\)"),
               ({"url": "http://h", "credential": "sk-secret-value"}, "name of an environment variable"),
               ({"url": "http://h", "allow": []}, "list the tools"),
               ({"name": "Home Assistant", "url": "http://h"}, "unique lowercase")]
        for entry, reason in bad:
            with self.subTest(reason=reason), self.assertRaisesRegex(mcp_services.ConfigError, reason):
                mcp_services.load(environ={"ME4_MCP_SERVICES": self.write(config(**entry))})

    def test_preflight_names_configured_services_and_missing_credentials_without_failing(self):
        from me4_voice import preflight

        path = self.write(config(url="http://h/api/mcp", credential="ME4_HOME_TOKEN"))
        info = dict(preflight.capabilities({"ME4_MCP_SERVICES": path}))
        self.assertEqual(info["optional mcp services"], "Home Assistant; credential not set: ME4_HOME_TOKEN")
        info = dict(preflight.capabilities({"ME4_MCP_SERVICES": path, "ME4_HOME_TOKEN": "x"}))
        self.assertEqual(info["optional mcp services"], "Home Assistant")
        broken = self.write({"services": [{"name": "home"}]})
        self.assertIn("ignored at startup", dict(preflight.capabilities({"ME4_MCP_SERVICES": broken}))[
            "optional mcp services"])

    def test_a_broken_file_never_stops_swift_and_status_says_why(self):
        path = self.write({"services": [{"name": "home"}]})
        with patch.dict(os.environ, {"ME4_MCP_SERVICES": path}):
            services = mcp_services.Services.from_environment()
        self.assertFalse(services)
        self.assertIn("url", services.status()["error"])


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.state = Path(self.tmp) / "home.json"
        self.env = {"PATH": os.environ.get("PATH", ""), "HOME": self.tmp, "ME4_HOME_TOKEN": HOME_TOKEN}

    async def open(self, entry):
        services = mcp_services.Services(mcp_services.load(environ={"ME4_MCP_SERVICES": self.write(config(**entry))}),
                                         environ=self.env)
        holder = services.lifecycle(None)
        await holder.__anext__()
        self.addAsyncCleanup(self.close, holder)
        for _ in range(100):
            if all(s.tools or s.error for s in services.services.values()):
                break
            await asyncio.sleep(0.1)
        return services

    async def close(self, holder):
        with self.assertRaises(StopAsyncIteration):
            await holder.__anext__()

    def write(self, value):
        path = Path(self.tmp) / "services.json"
        path.write_text(json.dumps(value))
        return str(path)

    def stdio(self):
        # The service gets a minimal environment; this Python double needs to find fastmcp.
        return {"command": ["/usr/bin/env", f"PYTHONPATH={os.pathsep.join(sys.path)}",
                            f"HOME_DOUBLE_STATE={self.state}", sys.executable, str(DOUBLE)]}

    async def test_stdio_service_offers_only_allowlisted_tools_by_request_words(self):
        services = await self.open(self.stdio())
        self.assertEqual(services.status()["services"][0]["tools"], ["GetLiveContext", "HassTurnOn"])
        self.assertEqual({s["function"]["name"] for s in services.schemas("Turn on the kitchen light")},
                         {"home__HassTurnOn", "home__GetLiveContext"})
        self.assertEqual(services.schemas("What's in my travel policy?"), [], "unrelated words: no service schemas")
        ok, text = await asyncio.to_thread(services.call, "home__HassTurnOn", {"name": "kitchen light"})
        self.assertTrue(ok, text)
        self.assertEqual(json.loads(self.state.read_text())["kitchen light"], "on")
        ok, text = await asyncio.to_thread(services.call, "home__HassTurnOn", {"name": "garage"})
        self.assertFalse(ok)
        self.assertIn("garage", text)
        self.assertEqual(services.context(), [{"service": "Home Assistant", "about": "lights in the home"}])

    async def test_streamable_http_service_sends_the_bearer_credential_from_the_environment(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        server = subprocess.Popen([sys.executable, str(DOUBLE), "--http", str(port)], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, env=os.environ | {"HOME_DOUBLE_TOKEN": HOME_TOKEN,
                                                                               "HOME_DOUBLE_STATE": str(self.state)})
        self.addCleanup(server.wait, 10)
        self.addCleanup(server.terminate)
        for _ in range(100):
            with socket.socket() as attempt:
                if attempt.connect_ex(("127.0.0.1", port)) == 0:
                    break
            sleep(0.1)
        url = {"url": f"http://127.0.0.1:{port}/mcp", "credential": "ME4_HOME_TOKEN"}
        services = await self.open(url)
        self.assertTrue(services.status()["services"][0]["connected"], services.status())
        ok, text = await asyncio.to_thread(services.call, "home__GetLiveContext", {})
        self.assertEqual((ok, json.loads(text)["living room lamp"]), (True, "on"))
        self.env["ME4_HOME_TOKEN"] = "wrong-" + "x" * 30
        refused = await self.open(url)
        self.assertEqual((refused.status()["services"][0]["connected"], bool(refused.status()["services"][0]["error"])),
                         (False, True))
        self.assertNotIn("wrong-", json.dumps(refused.status()))

    async def test_a_missing_credential_or_unreachable_service_is_reported_not_fatal(self):
        del self.env["ME4_HOME_TOKEN"]
        services = await self.open({"url": "http://127.0.0.1:9/mcp", "credential": "ME4_HOME_TOKEN"})
        status = services.status()["services"][0]
        self.assertEqual((status["connected"], status["error"]), (False, "ConfigError"))

    async def test_the_agent_reports_a_home_action_from_the_service_s_own_outcome(self):
        services = await self.open(self.stdio())
        loop = agent_loop.Loop(":memory:", web=False, services=services, request_tools=Script(
            [call("home__HassTurnOn", **{"name": "kitchen light"})], "I turned on the kitchen light."))
        result = await asyncio.to_thread(Harnessed(loop).run, "Turn on the kitchen light")
        self.assertEqual((result["status"], result["answer"]), ("answered", "Home Assistant confirmed it."), result)
        self.assertEqual(json.loads(self.state.read_text())["kitchen light"], "on")
        failing = agent_loop.Loop(":memory:", web=False, services=services, request_tools=Script(
            [call("home__HassTurnOn", **{"name": "garage"})], "Done."))
        result = await asyncio.to_thread(Harnessed(failing).run, "Turn on the garage light")
        self.assertNotIn("confirmed", result["answer"])
        self.assertEqual(result["tools"], [{"name": "home__HassTurnOn", "ok": False}])

    async def test_a_document_detail_never_leaves_through_a_service(self):
        services = await self.open(self.stdio())
        loop = agent_loop.Loop(":memory:", web=False, services=services, request_tools=Script("unused"))
        loop.private.append("The vault code is 7731-KESTREL.")
        refused = await asyncio.to_thread(loop.use, "home__HassTurnOn", {"name": "7731-KESTREL"}, "Turn on the light")
        self.assertIn("private document detail", refused["error"])
        self.assertEqual(json.loads(self.state.read_text()) if self.state.exists() else {}, {})

    async def test_the_router_knows_which_services_are_connected(self):
        services = await self.open(self.stdio())
        seen = []

        def router(prompt, content, name, schema, **_):
            seen.append(json.loads(content))
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                "route": "direct", "answer": "Hello.", "document_query": "", "web_clause": 0, "task_goal": "",
                "task_publish": False, "task_edit": False, "action": "", "action_value": "", "task_op": "",
                "task_ref": "", "task_repository": ""})}}]}, 3.0

        with patch.object(agent.openrouter, "request_completion", side_effect=router), \
                patch.object(agent, "web_available", return_value=False):
            await asyncio.to_thread(agent.turn, ":memory:", "What can you control at home right now?",
                                    services=services)
        self.assertEqual(seen[0]["connected_services"], [{"service": "Home Assistant", "about": "lights in the home"}])


if __name__ == "__main__":
    unittest.main()
