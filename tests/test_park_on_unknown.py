"""park_on_unknown: unrecognised frames produce PARK, never a tap."""

import json
import os
import tempfile
import unittest

import cv2
import numpy as np

from tests import fixtures
from zerosail_driver import config as config_module
from zerosail_driver import policy
from zerosail_driver.audit import AuditLog, sha256_file
from zerosail_driver.detection import Detector, STATE_UNKNOWN
from zerosail_driver.driver import Driver
from zerosail_driver.transport import DryRunTransport


class ParkTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.detector = Detector(fixtures.TEMPLATES,
                                {"compare": 0.05, "select": 0.2})

    def test_blank_frame_is_unknown_and_parks(self):
        image = np.zeros((768, 1024, 3), np.uint8)
        state = self.detector.detect(image)
        self.assertEqual(state.state, STATE_UNKNOWN)
        action = policy.decide(state, config_module.default_config(), 1)
        self.assertTrue(action.park)
        self.assertEqual(action.taps, ())
        self.assertEqual(action.kind, "park")

    def test_driver_parks_with_frame_hash_instead_of_tapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            frame_path = os.path.join(tmp, "blank.png")
            cv2.imwrite(frame_path, np.zeros((768, 1024, 3), np.uint8))
            audit_path = os.path.join(tmp, "audit.jsonl")
            transport = DryRunTransport([frame_path])
            with AuditLog(audit_path, dry_run=True) as audit_log:
                driver = Driver(config_module.default_config(), transport,
                                self.detector, audit_log)
                result = driver.run()
            self.assertTrue(result.parked)
            self.assertEqual(result.park_seq, 1)
            self.assertEqual(transport.recorded_taps, [])
            with open(audit_path, "r", encoding="ascii") as handle:
                records = [json.loads(line) for line in handle]
            self.assertEqual(len(records), 1)
            record = records[0]
            self.assertEqual(record["action"]["type"], "park")
            self.assertEqual(record["action"]["taps"], [])
            self.assertTrue(record["action"]["park"])
            self.assertEqual(record["frame"]["sha256"], sha256_file(frame_path))
            self.assertTrue(record["dry_run"])
            self.assertFalse(record["live"])
            self.assertEqual(record["state"], STATE_UNKNOWN)


if __name__ == "__main__":
    unittest.main()
