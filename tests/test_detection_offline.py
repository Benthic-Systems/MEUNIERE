"""Offline replay on the 39 labelled frames.

Acceptance: the Attack button is found in every attack-visible frame
under the 0.05 compare threshold, and the card-colour argmin is correct
at all 65 labelled card positions.
"""

import os
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

from tests import fixtures
from zerosail_driver.detection import DetectionError, Detector


@unittest.skipUnless(fixtures.labelled_available(),
                     "labelled selection.tsv not available")
class LabelledReplayTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.detector = Detector(fixtures.TEMPLATES,
                                {"compare": 0.05, "select": 0.2})
        cls.rows = fixtures.read_selection()
        cls.states = {}
        for row in cls.rows:
            image = cv2.imread(row["abs_path"], cv2.IMREAD_COLOR)
            cls.states[row["abs_path"]] = cls.detector.detect(image)

    def test_attack_button_found_in_all_attack_visible_frames(self):
        attack_rows = [r for r in self.rows if r["category"] == "attack_visible"]
        self.assertEqual(len(attack_rows), 26)
        found = sum(1 for r in attack_rows
                    if self.states[r["abs_path"]].attack.score < 0.05)
        self.assertEqual(found, 26)

    def test_card_colour_argmin_at_all_labelled_positions(self):
        card_gt = fixtures.read_card_gt()
        card_rows = [r for r in self.rows if r["category"] == "card_selection"]
        self.assertEqual(len(card_rows), 13)
        positions = 0
        correct = 0
        for row in card_rows:
            labels, _source = card_gt[row["file_relpath"]]
            state = self.states[row["abs_path"]]
            for slot in range(5):
                positions += 1
                correct += int(state.cards[slot].color == labels[slot])
        self.assertEqual(positions, 65)
        self.assertEqual(correct, 65)

    def test_card_frames_are_card_selection_state(self):
        card_rows = [r for r in self.rows if r["category"] == "card_selection"]
        for row in card_rows:
            self.assertEqual(self.states[row["abs_path"]].state,
                             "CARD_SELECTION", row["file_relpath"])


class ResultsTemplateTests(unittest.TestCase):
    """Results-display detection with a synthetic template (fully offline).

    The real candidate template is UNVALIDATED across sessions; these tests
    pin the mechanism only: a configured template that matches yields
    RESULTS_DISPLAY, a non-match does not, and the state cannot appear or
    override other states when the template is not configured.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        rng = np.random.default_rng(1234)
        pattern = rng.integers(40, 220, size=(24, 32, 3), dtype=np.uint8)
        self.template = os.path.join(self.tmp.name, "results.png")
        cv2.imwrite(self.template, pattern)
        self.frame_hit = np.zeros((768, 1024, 3), np.uint8)
        self.frame_hit[400:424, 500:532] = pattern
        self.frame_miss = np.zeros((768, 1024, 3), np.uint8)
        self.thresholds = {"compare": 0.05, "select": 0.2}

    def _detector(self, results_template):
        return Detector(fixtures.TEMPLATES, self.thresholds,
                        results_template=results_template)

    def test_matching_frame_is_results_display(self):
        state = self._detector(self.template).detect(self.frame_hit)
        self.assertEqual(state.state, "RESULTS_DISPLAY")
        self.assertIsNotNone(state.results)
        self.assertIn("results", state.scores_json())

    def test_non_matching_frame_is_not_results_display(self):
        state = self._detector(self.template).detect(self.frame_miss)
        self.assertNotEqual(state.state, "RESULTS_DISPLAY")
        self.assertGreaterEqual(state.results.score, 0.05)

    def test_state_cannot_appear_without_a_configured_template(self):
        state = self._detector(None).detect(self.frame_hit)
        self.assertNotEqual(state.state, "RESULTS_DISPLAY")
        self.assertIsNone(state.results)
        self.assertNotIn("results", state.scores_json())

    def test_unreadable_results_template_is_an_error(self):
        with self.assertRaises(DetectionError):
            self._detector(os.path.join(self.tmp.name, "missing.png"))

    def test_empty_results_template_file_is_an_error(self):
        empty = os.path.join(self.tmp.name, "empty.png")
        open(empty, "wb").close()
        with self.assertRaises(DetectionError):
            self._detector(empty)

    def test_zero_sized_results_template_is_an_error(self):
        zero = np.zeros((0, 10, 3), np.uint8)
        with mock.patch("zerosail_driver.detection.cv2.imread",
                        return_value=zero):
            with self.assertRaises(DetectionError) as ctx:
                self._detector("synthetic.png")
        self.assertIn("empty", str(ctx.exception))

    def test_oversized_results_template_is_an_error(self):
        for width, height in ((1030, 12), (12, 800)):
            path = os.path.join(self.tmp.name, "oversized-%dx%d.png" % (width, height))
            cv2.imwrite(path, np.zeros((height, width, 3), np.uint8))
            with self.assertRaises(DetectionError) as ctx:
                self._detector(path)
            self.assertIn("must fit within", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
