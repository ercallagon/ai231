"""Per-turn provider spend and the daily ledger that outlives expiring conversation turns (no provider calls)."""

import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from me4_voice import agent, conversation


class SpendTests(unittest.TestCase):
    def test_spend_is_summed_from_nested_usage_without_double_counting_details(self):
        spend = {"cost_usd": 0.0, "search_credits": 0.0}
        research = {"tavily": [{"credits": 1}, {"credits": 2}],
                    "openrouter": [{"cost": 0.003, "cost_details": {"upstream_inference_cost": 0.003}},
                                   {"cost": 0.001, "model_requests": 2}]}
        loop = {"openrouter": [{"cost": 0.0005}], "rounds": 2, "tools": [research, {"cost": 0.0002}]}
        agent.tally({"cost": 0.0001}, spend)  # the router
        agent.tally(loop, spend)
        self.assertAlmostEqual(spend["cost_usd"], 0.0048)
        self.assertEqual(spend["search_credits"], 3)
        agent.tally({"cost": True, "credits": "2", "usage": None}, spend)  # malformed values are ignored
        self.assertAlmostEqual(spend["cost_usd"], 0.0048)

    def test_the_daily_ledger_survives_a_restart_and_expired_turns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.sqlite"
            store = conversation.Conversations(path)
            for cost, credits in ((0.002, 1), (0.001, 0), (None, None)):
                store.record("a" * 32, f"r{cost}", "What's new?", {"status": "answered", "answer": "x", "route": "web",
                                                                  "cost_usd": cost, "search_credits": credits})
            store.close()
            store = conversation.Conversations(path)  # a service restart
            with patch.object(conversation, "TTL_S", -1):  # every turn expires; the totals do not
                store.record("b" * 32, "r", "Hi", {"status": "answered", "answer": "Hi", "route": "direct",
                                                   "cost_usd": 0.0001, "search_credits": 0})
            self.assertEqual(store.history("a" * 32), [])
            spend = store.spend()
            self.assertEqual((spend["today"]["turns"], spend["today"]["search_credits"]), (4, 1))
            self.assertAlmostEqual(spend["today"]["cost_usd"], 0.0031)
            self.assertEqual(spend["last_7_days"], spend["today"])
            store.close()


if __name__ == "__main__":
    unittest.main()
