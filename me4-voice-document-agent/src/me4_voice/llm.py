"""LangChain chat models on ME4's qualified OpenRouter route.

LangChain builds the conversation, tool calls and parsing; the request itself is ME4's pinned one: this httpx
transport passes LangChain's messages and tools to openrouter.request_tools (model, provider route without
fallbacks, low reasoning, token cap, no redirects), so the body OpenRouter receives is the qualified body and
every request is metered where ME4 meters it. Anything LangChain asks for that this route does not carry
(streaming, a forced tool choice, other sampling settings) is refused rather than silently dropped.
"""

import json

import httpx
from langchain_openai import ChatOpenAI

from . import openrouter

CARRIED = {"model", "messages", "tools", "stream"}


class PinnedTransport(httpx.BaseTransport):
    def __init__(self, request_tools, record):
        self.request_tools, self.record = request_tools, record

    def handle_request(self, request):
        body = json.loads(request.content)
        if extra := set(body) - CARRIED:
            raise RuntimeError(f"Refused OpenRouter parameters the pinned route does not carry: {sorted(extra)}.")
        if body.get("stream") or body.get("model") != openrouter.MODEL:
            raise RuntimeError("Refused a streamed or unpinned OpenRouter request.")
        completion, elapsed = self.request_tools(body["messages"], body.get("tools") or [])
        self.record(completion.get("usage"), elapsed)
        for choice in completion.get("choices") or []:
            unique_ids((choice.get("message") or {}).get("tool_calls") or [])
        parsed = {"id": "gen-unknown", "object": "chat.completion", "created": 0, "model": openrouter.MODEL} | completion
        return httpx.Response(200, json=parsed, request=request)


def unique_ids(calls):
    """Provider tool-call IDs are not guaranteed unique (or present); LangChain pairs results by ID and would drop
    the duplicates, so a step whose IDs repeat gets positional ones."""
    ids = [call.get("id") for call in calls]
    if len(set(ids)) != len(ids) or not all(ids):
        for index, call in enumerate(calls):
            call["id"] = f"{call.get('id') or 'call'}-{index}"


def chat_model(request_tools=None, record=lambda usage, elapsed: None):
    """A ChatOpenAI whose every request goes through ME4's pinned route; no SDK retries (spend stays bounded)."""
    transport = PinnedTransport(request_tools or openrouter.request_tools, record)
    return ChatOpenAI(model=openrouter.MODEL, api_key="sent-by-openrouter-module",
                      base_url="https://openrouter.ai/api/v1", max_retries=0, timeout=45,
                      http_client=httpx.Client(transport=transport))
