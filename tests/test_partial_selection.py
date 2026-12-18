"""Regression tests for the partial-selection status note."""
import unittest

from zerosail_driver import policy
from zerosail_driver.config import default_config
from zerosail_driver.detection import partial_color_note


class PartialColorNoteTests(unittest.TestCase):
    def test_note_counts(self):
        for n in (1, 2, 3, 4):
            self.assertEqual(
                partial_color_note(n),
                "color matches: %d/%d" % (n, 5))


class _PartialState:
    """Minimal stand-in for a frame that is UNKNOWN with a partial
    number of confirmed card slots."""

    def __init__(self, detail):
        self.state = "UNKNOWN"
        self.detail = detail

    def scores_json(self):
        return {"attack": {"score": 1.0, "x": 0, "y": 0},
                "cards": [], "np_gauge_means": [0.0, 0.0, 0.0],
                "np_available": [False, False, False]}


class PartialSelectionPolicyTests(unittest.TestCase):
    def test_policy_parks_on_partial_selection(self):
        detail = ("color matches: 3/5; "
                  "attack=0.282663 present=false colors=3/5")
        action = policy.decide(_PartialState(detail), default_config(), 1)
        self.assertTrue(action.park)
        self.assertEqual(list(action.taps), [])
        self.assertIn("color matches: 3/5", action.reason)


if __name__ == "__main__":
    unittest.main()
