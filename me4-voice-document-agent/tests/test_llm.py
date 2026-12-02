"""LangChain on ME4's pinned OpenRouter route: the body OpenRouter receives is the qualified one, a failure is one
request (no SDK retries), and no LangSmith client is ever built. Offline: the HTTP layer is a double."""

import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parent))
HAS_LANGCHAIN = importlib.util.find_spec("langchain") is not None


def completion(message):
    return {"choices": [{"finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0.00001}}


@unittest.skipUnless(HAS_LANGCHAIN, "LangChain is not installed in this environment")
class PinnedRouteTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"LANGSMITH_TRACING": "false"}))

    def test_the_request_body_is_the_qualified_one_across_a_tool_round(self):
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

        from me4_voice import agent_loop, harness, llm, openrouter

        call = {"id": "c1", "type": "function", "function": {"name": "calculate",
                                                             "arguments": json.dumps({"expression": "2 * 3"})}}
        sent = []
        with patch.object(openrouter, "post", side_effect=lambda body, timeout: (
                sent.append(body), (completion({"role": "assistant", "content": "6"}), 1.0))[1]):
            model = llm.chat_model().bind_tools(harness.tools(None, "What is 2 times 3?"))
            model.invoke([SystemMessage("Rules."), HumanMessage("What is 2 times 3?"),
                          AIMessage("", tool_calls=[{"id": "c1", "name": "calculate", "args": {"expression": "2 * 3"}}]),
                          ToolMessage(json.dumps({"value": 6}), tool_call_id="c1", name="calculate")])
            openrouter.request_tools([{"role": "system", "content": "Rules."},
                                      {"role": "user", "content": "What is 2 times 3?"},
                                      {"role": "assistant", "content": None, "tool_calls": [call]},
                                      {"role": "tool", "tool_call_id": "c1", "content": json.dumps({"value": 6})}],
                                     agent_loop.tool_schemas())
        langchain_body, loop_body = sent
        self.assertEqual(langchain_body["tools"], loop_body["tools"])
        self.assertEqual({k: v for k, v in langchain_body.items() if k != "messages"},
                         {k: v for k, v in loop_body.items() if k != "messages"})
        for ours, theirs in zip(langchain_body["messages"], loop_body["messages"], strict=True):
            self.assertEqual({k: v for k, v in ours.items() if v not in (None, "")},
                             {k: v for k, v in theirs.items() if v not in (None, "")})

    def test_web_research_is_offered_only_when_a_search_key_is_configured(self):
        # Live 2026-11-29: offered without a key, it took the rounds meant for reading a named GitHub repository.
        from me4_voice import agent, agent_loop, harness

        for available in (False, True):
            with self.subTest(available=available), patch.object(agent, "web_available", return_value=available):
                names = [tool.name for tool in harness.tools(None, "Compare pallets/click and fastapi/typer")]
                self.assertEqual("web_research" in names, available)
                self.assertEqual([s["function"]["name"] for s in agent_loop.tool_schemas()],
                                 [name for name in names])
                self.assertIn("search_documents", names)

    def test_tool_exposure_follows_this_turns_connected_capabilities(self):
        from me4_voice import agent, agent_loop, harness

        names = lambda state: {tool.name for tool in harness.tools(state, "Compare two sources.")}
        with patch.object(agent, "web_available", side_effect=AssertionError("Use the turn's web decision.")):
            offline = agent_loop.Loop("fixture.sqlite", web=False)
            self.assertEqual(names(offline), {"search_documents", "table_calculation", "calculate"})
            full = agent_loop.Loop("fixture.sqlite", web=True, devices=object(), desk=object(), submit=lambda _: None)
            self.assertEqual(names(full), set(agent_loop.TOOLS))

    def test_a_server_error_is_exactly_one_request(self):
        from me4_voice import llm, openrouter

        opened = []

        class Opener:
            def open(self, request, timeout):
                opened.append(json.loads(request.data))
                raise HTTPError(request.full_url, 500, "Server Error", {}, io.BytesIO(b"{}"))

        with patch.object(openrouter, "api_key", return_value="test-key"), \
                patch.object(openrouter, "build_opener", return_value=Opener()):
            with self.assertRaises(RuntimeError):
                llm.chat_model().invoke("Say hi.")
        self.assertEqual(len(opened), 1, "no SDK or transport retry")

    def test_unsupported_parameters_are_refused_not_dropped(self):
        from me4_voice import llm, openrouter

        with patch.object(openrouter, "post", side_effect=AssertionError("sent")):
            with self.assertRaisesRegex(RuntimeError, "does not carry"):
                llm.chat_model().bind(temperature=0.2).invoke("Say hi.")
            with self.assertRaisesRegex(RuntimeError, "streamed"):
                list(llm.chat_model().stream("Say hi."))

    def test_no_langsmith_client_is_built(self):
        import langsmith

        from me4_voice import llm, openrouter

        built, init = [], langsmith.Client.__init__

        def counted(client, *args, **kwargs):  # tracer errors are swallowed in its thread: count, don't raise
            built.append(1)
            init(client, *args, **kwargs)

        with patch.object(langsmith.Client, "__init__", counted), \
                patch.object(openrouter, "post", return_value=(completion({"role": "assistant", "content": "hi"}), 1.0)):
            self.assertEqual(llm.chat_model().invoke("Say hi.").text, "hi")
        self.assertEqual(built, [], "no LangSmith client (and so no trace upload)")


    def test_an_agent_turn_never_traces_even_when_the_environment_enables_it(self):
        import langsmith

        from me4_voice import harness
        from test_agent_loop import LoopTests, Script

        built, init = [], langsmith.Client.__init__

        def counted(client, *args, **kwargs):
            built.append(1)
            init(client, *args, **kwargs)

        case = LoopTests("test_composes_documents_web_and_exact_arithmetic_with_every_figure_verified")
        case.setUp()
        self.addCleanup(case.doCleanups)
        loop = case.loop(Script("Hello there."))
        loop = getattr(loop, "loop", loop)  # the bare tool state
        with patch.dict(os.environ, {"LANGSMITH_TRACING": "true", "LANGSMITH_API_KEY": "lsv2-not-a-key"}), \
                patch.object(langsmith.Client, "__init__", counted):
            result = harness.run(loop, "Say hello.")
        self.assertEqual((result["status"], built), ("answered", []))


if __name__ == "__main__":
    unittest.main()
