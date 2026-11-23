from types import SimpleNamespace
import json
import unittest
from unittest.mock import AsyncMock, patch

try:
    from me4_voice import voice_server
except ImportError:  # aiohttp is in requirements-voice.txt
    voice_server = None


def request(body, content_type="application/json"):
    return SimpleNamespace(content_type=content_type, json=AsyncMock(return_value=body))


@unittest.skipIf(voice_server is None, "voice requirements not installed")
class WebResearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        async def run_inline(call, *args):
            return call(*args)

        self.enterContext(patch.object(voice_server.asyncio, "to_thread", side_effect=run_inline))

    async def test_research_passes_through_web_citations(self):
        result = {"status": "answered", "answer": "October 7", "sources": [
            {"id": "W1", "url": "https://python.org/path?q=version#release", "quote": "October 7"},
        ]}
        with patch.object(voice_server, "research", return_value=result) as research:
            response = await voice_server.research_query(request({"question": "When?", "domain": "python.org"}))
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.text), result)
        research.assert_called_once_with("When?", ("python.org",))

    async def test_invalid_requests_never_call_the_provider(self):
        with patch.object(voice_server, "research") as research:
            for body, content_type, expected in [
                ({"question": "When?"}, "text/plain", 415),
                ({"question": " "}, "application/json", 400),
                ({"question": "When?", "domain": "https://python.org/path"}, "application/json", 400),
            ]:
                with self.subTest(body=body, content_type=content_type):
                    response = await voice_server.research_query(request(body, content_type))
                    self.assertEqual(response.status, expected)
        research.assert_not_called()

    async def test_provider_failure_is_distinct_from_abstention(self):
        with patch.object(voice_server, "research", side_effect=RuntimeError("provider details")):
            response = await voice_server.research_query(request({"question": "When?"}))
        self.assertEqual(response.status, 502)
        self.assertNotIn("provider details", response.text)
