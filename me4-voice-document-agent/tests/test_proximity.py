import os
import unittest
from unittest import mock

from me4_voice import progressive as P


class ProximityTest(unittest.TestCase):
    def test_asked_terms_close_together_and_in_order_score_higher_than_scattered_ones(self):
        terms = [P._stem(t) for t in ["posted", "workers", "construction", "sector"]]
        close = "In 2022 posted workers in the construction sector made up 41% of all postings."
        scattered = ("Workers were counted. " + "Filler words follow here. " * 12 + "The construction data. "
                     + "More filler text. " * 12 + "A sector note. " + "Even more. " * 12 + "Posted later.")
        self.assertGreater(P.proximity_bonus(terms, close), P.proximity_bonus(terms, scattered))
        self.assertAlmostEqual(P.proximity_bonus(terms, close), P.PROXIMITY_WEIGHT * (1 + 2 / 3))  # "in the" splits one pair
        self.assertEqual(P.proximity_bonus([], close), 0.0)
        self.assertEqual(P.proximity_bonus(terms, ""), 0.0)

    def test_window_and_plural_folding(self):
        terms = [P._stem(t) for t in ["policies", "pensions"]]
        self.assertEqual(terms, ["policy", "pension"])
        far = "policy " + "x " * 60 + "pension"
        self.assertAlmostEqual(P.proximity_bonus(terms, far), P.PROXIMITY_WEIGHT * 0.5)

    def test_flag_is_opt_in(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(P.proximity_enabled())
        with mock.patch.dict(os.environ, {"ME4_PROXIMITY": "1"}):
            self.assertTrue(P.proximity_enabled())


if __name__ == "__main__":
    unittest.main()
