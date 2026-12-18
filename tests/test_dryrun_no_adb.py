"""Dry runs must never spawn a process, in particular never adb."""

import json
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

    def test_dismiss_action_does_not_count_as_attack_in_dryrun(self):
        class _State:
            def __init__(self, state):
                self.state = state
                self.detail = "stub"
                self.np_available = [False, False, False]
                self.np_gauge_means = [0.0, 0.0, 0.0]

            def scores_json(self):
                return {"attack": {"score": 1.0, "x": 0, "y": 0}, "cards": [],
                        "np_gauge_means": [0.0, 0.0, 0.0],
                        "np_available": [False, False, False]}

        class _ScriptedDetector:
            def __init__(self, states):
                self.states = list(states)
                self.calls = 0

            def detect(self, image, np_charge_threshold=55.0):
                state = self.states[min(self.calls, len(self.states) - 1)]
                self.calls += 1
                return state

        with tempfile.TemporaryDirectory() as tmp:
            frame = os.path.join(tmp, "blank.png")
            cv2.imwrite(frame, np.zeros((768, 1024, 3), np.uint8))
            audit_path = os.path.join(tmp, "audit.jsonl")
            cfg = config_module.default_config()
            cfg["results_dismiss"] = {"enabled": True, "template": "synthetic.png",
                                      "coord": [512, 384], "max_taps": 1}
            cfg["wave"]["source"] = "increment_after_attack"
            transport = DryRunTransport([frame, frame])
            detector = _ScriptedDetector([_State("RESULTS_DISPLAY"),
                                          _State("CARD_SELECTION")])
            with AuditLog(audit_path, dry_run=True) as audit_log:
                Driver(cfg, transport, detector, audit_log).run()
            self.assertEqual(list(transport.recorded_taps)[0], (512, 384))
            with open(audit_path, "r", encoding="ascii") as handle:
                records = [json.loads(line) for line in handle if line.strip()]
            self.assertEqual(len(records), 2)
            self.assertEqual(records[0]["action"]["type"], "dismiss")
            self.assertEqual(records[0]["turn"], 1)
            self.assertEqual(records[1]["turn"], 1)  # dismiss was not an attack
            self.assertEqual(records[1]["wave"], 1)  # wave did not advance


if __name__ == "__main__":
    unittest.main()
