"""Coordinate mapping round-trip tests, including the 4:3 letterbox."""

import unittest
from fractions import Fraction

from zerosail_driver import coords

ATTACK = (915, 590)
CARD_SLOTS = ((130, 520), (320, 520), (510, 520))
POINTS = (ATTACK,) + CARD_SLOTS


class CoordTests(unittest.TestCase):

    def test_letterbox_constants(self):
        self.assertEqual(coords.SCREEN_WIDTH, 1024)
        self.assertEqual(coords.SCREEN_HEIGHT, 768)
        self.assertEqual(coords.LETTERBOX_TOP, 96)
        self.assertEqual(coords.CONTENT_HEIGHT, 576)
        self.assertEqual(coords.LETTERBOX_TOP + coords.CONTENT_HEIGHT, 672)

    def test_known_game_values(self):
        # Attack tap (915,590) in a 1280x720 reference.
        self.assertEqual(coords.screen_to_game(*ATTACK),
                         (Fraction(4575, 4), Fraction(1235, 2)))
        self.assertEqual(
            coords.game_to_screen(Fraction(4575, 4), Fraction(1235, 2)),
            (Fraction(915), Fraction(590)))

    def test_letterbox_edges(self):
        self.assertEqual(coords.game_to_screen(0, 0), (0, 96))
        self.assertEqual(coords.game_to_screen(1280, 720), (1024, 672))
        self.assertEqual(coords.screen_to_game(0, 96), (0, 0))
        self.assertEqual(coords.screen_to_game(1024, 672), (1280, 720))

    def test_game_screen_roundtrip_exact(self):
        for x, y in POINTS:
            gx, gy = coords.screen_to_game(x, y)
            self.assertEqual(coords.game_to_screen(gx, gy),
                             (Fraction(x), Fraction(y)))
            gx, gy = coords.game_to_screen(x, y)
            self.assertEqual(coords.screen_to_game(gx, gy),
                             (Fraction(x), Fraction(y)))

    def test_guest_screen_identity(self):
        for x, y in POINTS:
            self.assertEqual(coords.guest_to_screen(x, y),
                             (Fraction(x), Fraction(y)))
            self.assertEqual(coords.screen_to_guest(x, y),
                             (Fraction(x), Fraction(y)))

    def test_tap_rounding_is_stable(self):
        for point in POINTS:
            game = coords.screen_to_game(*point)
            self.assertEqual(coords.to_tap(*coords.game_to_screen(*game)), point)

    def test_rect_transform(self):
        rect = coords.round_rect(coords.game_rect_to_screen(
            (1155, 635, 1210, 682)))
        self.assertEqual(rect, (924, 604, 968, 642))


if __name__ == "__main__":
    unittest.main()
