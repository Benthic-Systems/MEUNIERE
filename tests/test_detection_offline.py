"""Offline replay on the 39 labelled frames.

Acceptance: the Attack button is found in every attack-visible frame
under the 0.05 compare threshold, and the card-colour argmin is correct
at all 65 labelled card positions.
"""

import unittest

import cv2

from tests import fixtures
from zerosail_driver.detection import Detector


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


if __name__ == "__main__":
    unittest.main()
