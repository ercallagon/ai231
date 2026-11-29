"""Offline candidate settings for the Batch 1 routing and substantive-latency A/B."""

from functools import partial

from me4_voice import agent, openrouter


def candidate_router_prompt():
    return agent.ROUTE_PROMPT.replace(
        "Use web for public facts needing verification or current information",
        "Use direct for stable, widely known facts such as capitals, definitions and settled history. "
        "Use web for changing facts such as current populations, prices, schedules and news, or when the user "
        "asks for sources. Apply this rule separately to each follow-up. "
        "Use web for other public facts needing verification or current information",
        1,
    ).replace(
        "Use task when the user asks Swift",
        "Queue self-contained builds directly with task. When facts must be gathered from documents or "
        "the web before building, keep the agent route. Use task when the user asks Swift",
        1,
    )


candidate_web_selector = partial(openrouter.complete, effort="minimal")
