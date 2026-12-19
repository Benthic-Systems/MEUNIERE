import unittest
from zerosail_driver.marker_confirm import confirm_picks


class ConfirmPicksTests(unittest.TestCase):
    # baseline={} = a known pre-tap frame with no badges; None is UNKNOWN.

    def test_complete(self):
        self.assertEqual(
            confirm_picks([0, 1, 2], {0: {1}, 1: {2}, 2: {3}}, baseline={}),
            "complete")

    def test_unknown_baseline_never_complete(self):
        for baseline in (None, {0: None}, {0: 1}, "garbage"):
            with self.subTest(baseline=baseline):
                self.assertEqual(
                    confirm_picks([0, 1, 2], {0: {1}, 1: {2}, 2: {3}},
                                  baseline=baseline),
                    "unverified")

    def test_two_correct(self):
        self.assertEqual(
            confirm_picks([0, 1, 2], {0: {1}, 1: {2}, 2: set()}, baseline={}),
            "unverified")

    def test_missing(self):
        self.assertEqual(
            confirm_picks([0, 1, 2], {0: {1}, 1: set(), 2: {3}}, baseline={}),
            "unverified")

    def test_duplicates(self):
        self.assertEqual(
            confirm_picks([0, 1, 2], {0: {1, 2}, 1: {2}, 2: {3}}, baseline={}),
            "unverified")

    def test_wrong_slots(self):
        self.assertEqual(
            confirm_picks([0, 1, 2], {0: {2}, 1: {1}, 2: {3}}, baseline={}),
            "unverified")

    def test_extra_slot(self):
        self.assertEqual(
            confirm_picks([0, 1, 2], {0: {1}, 1: {2}, 2: {3}, 3: {1}},
                          baseline={}),
            "unverified")


if __name__ == "__main__":
    unittest.main()
