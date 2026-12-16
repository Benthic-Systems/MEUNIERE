"""CLI helper tests (frame resolution); no adb is involved anywhere."""

import os
import tempfile
import unittest

import cv2
import numpy as np

from zerosail_driver.cli import resolve_frames
from tests import fixtures


class ResolveFramesTests(unittest.TestCase):

    def test_directory_is_sorted(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("b.png", "a.png", "c.png"):
                cv2.imwrite(os.path.join(tmp, name),
                            np.zeros((8, 8, 3), np.uint8))
            frames = resolve_frames(tmp)
            self.assertEqual([os.path.basename(f) for f in frames],
                             ["a.png", "b.png", "c.png"])

    def test_single_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.png")
            cv2.imwrite(path, np.zeros((8, 8, 3), np.uint8))
            self.assertEqual(resolve_frames(path), [path])

    def test_path_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "list.txt")
            with open(path, "w", encoding="ascii") as handle:
                handle.write("one.png\n\ntwo.png\n")
            self.assertEqual(resolve_frames(path), ["one.png", "two.png"])

    @unittest.skipUnless(fixtures.labelled_available(),
                         "labelled selection.tsv not available")
    def test_selection_tsv(self):
        frames = resolve_frames(fixtures.LABELLED_TSV)
        self.assertEqual(len(frames), 39)
        self.assertTrue(all(f.endswith(".png") for f in frames))


if __name__ == "__main__":
    unittest.main()
