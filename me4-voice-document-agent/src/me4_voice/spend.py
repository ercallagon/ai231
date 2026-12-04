"""A hard spending ceiling for qualification runs over the document answer path.

Answers report provider cost in two shapes: one completion's metadata ({"usage": {"cost": ...}}) or a list of calls
({"calls": [{"cost": ...}]}). Reading only one let a 2026-12-04 run pass its ceiling, so cost is read recursively
(agent.tally) and any answer that reports no cost is charged the full reservation."""

from .agent import tally

USAGE_KEYS = ("usage", "retrieval_usage", "routing_usage")


def cost_of(result):
    spend = {"cost_usd": 0.0, "search_credits": 0.0}
    for key in USAGE_KEYS:
        tally(result.get(key), spend)
    return spend["cost_usd"]


class Budget:
    """allow() before each paid question, charge(result) after it; charge(None) when it raised."""

    def __init__(self, ceiling, reserve):
        self.ceiling, self.reserve = ceiling, reserve
        self.spent, self.unpriced = 0.0, 0

    def allow(self):
        return self.spent + self.reserve <= self.ceiling

    def charge(self, result):
        cost = cost_of(result) if result is not None else 0.0
        if cost <= 0:
            cost, self.unpriced = self.reserve, self.unpriced + 1
        self.spent += cost
        return cost
