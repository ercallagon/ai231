import unittest

from me4_voice.spend import Budget, cost_of

SINGLE = {"usage": {"id": "gen-1", "model": "m", "usage": {"cost": 0.0008, "cost_details": {"upstream_cost": 0.0008}}}}
FLAT = {"usage": {"prompt_tokens": 10, "cost": 0.0009}}
CALLS = {"usage": {"calls": [{"cost": 0.00026, "cost_details": {"upstream_inference_cost": 0.00026}},
                             {"cost": 0.0001}]},
         "retrieval_usage": {"cost": 0.00001}}


class SpendTests(unittest.TestCase):
    def test_both_usage_shapes_are_counted_once(self):
        self.assertAlmostEqual(cost_of(SINGLE), 0.0008)
        self.assertAlmostEqual(cost_of(FLAT), 0.0009)
        self.assertAlmostEqual(cost_of(CALLS), 0.00037)
        self.assertEqual(cost_of({"usage": None}), 0)

    def test_an_answer_without_a_cost_is_charged_the_reservation(self):
        budget = Budget(0.01, 0.003)
        self.assertEqual(budget.charge({"usage": {"calls": [{"prompt_tokens": 5}]}}), 0.003)
        self.assertEqual(budget.charge(None), 0.003)
        self.assertEqual(budget.unpriced, 2)

    def test_the_ceiling_is_never_passed_within_the_reservation(self):
        budget, asked = Budget(0.0100, 0.003), 0
        while budget.allow():
            budget.charge(CALLS | {"usage": {"calls": [{"cost": 0.0029}]}})
            asked += 1
        self.assertEqual(asked, 3)
        self.assertLessEqual(budget.spent, budget.ceiling)


if __name__ == "__main__":
    unittest.main()
