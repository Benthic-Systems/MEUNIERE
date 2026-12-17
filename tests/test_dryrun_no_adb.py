"""Dry runs must never spawn a process, in particular never adb."""

import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import cv2
import numpy as np

from tests import fixtures
from zerosail_driver import config as config_module
from zerosail_driver.audit import AuditLog
from zerosail_driver.detection import Detector
from zerosail_driver.driver import Driver
from zerosail_driver.transport import AdbTransport, DryRunTransport


def _forbidden(*args, **kwargs):
    raise AssertionError("process spawn attempted in a dry run: %r %r"
                         % (args, kwargs))


class NoAdbTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.detector = Detector(fixtures.TEMPLATES,
                                {"compare": 0.05, "select": 0.2})

    def _frames(self):
        """Three recorded card frames when available, else one blank frame."""
        if fixtures.labelled_available():
            rows = [r for r in fixtures.read_selection()
                    if r["category"] == "card_selection"]
            if len(rows) >= 3:
                return [r["abs_path"] for r in rows[:3]], 12
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "blank.png")
        cv2.imwrite(path, np.zeros((768, 1024, 3), np.uint8))
        return [path], 0

    def test_dryrun_spawns_no_process(self):
        frames, expected_taps = self._frames()
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = os.path.join(tmp, "audit.jsonl")
            transport = DryRunTransport(frames)
            with mock.patch.object(subprocess, "run", _forbidden), \
                    mock.patch.object(subprocess, "Popen", _forbidden), \
                    mock.patch.object(subprocess, "call", _forbidden), \
                    mock.patch.object(os, "system", _forbidden), \
                    mock.patch.object(AdbTransport, "__init__", _forbidden), \
                    mock.patch.object(time, "sleep") as sleep_mock:
                with AuditLog(audit_path, dry_run=True) as audit_log:
                    result = Driver(config_module.default_config(), transport,
                                    self.detector, audit_log).run()
            sleep_mock.assert_not_called()
            self.assertEqual(result.frames_processed, len(frames))
            self.assertEqual(len(transport.recorded_taps), expected_taps)
            with open(audit_path, "r", encoding="ascii") as handle:
                lines = [line for line in handle if line.strip()]
            self.assertEqual(len(lines), len(frames))

    def test_pure_modules_do_not_bind_subprocess(self):
        from zerosail_driver import audit, config, coords, detection, driver, policy
        for module in (audit, config, coords, detection, driver, policy):
            self.assertFalse(hasattr(module, "subprocess"), module.__name__)


if __name__ == "__main__":
    unittest.main()
