"""Offline candidate settings for the Batch 1 routing and substantive-latency A/B."""

from functools import partial

from me4_voice import agent, openrouter


def candidate_router_prompt():
    return agent.ROUTE_PROMPT.replace(
        "Use task when the user asks Swift",
        "Queue self-contained builds directly with task. When facts must be gathered from documents or "
        "the web before building, keep the agent route. Use task when the user asks Swift",
        1,
    )


candidate_web_selector = partial(openrouter.complete, effort="minimal")
