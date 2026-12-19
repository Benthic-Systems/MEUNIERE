"""Live command tests.  Every adb interaction is mocked; no process runs.

The tests pin the exact adb argv, the fail-closed consent and device
checks, the np-aware refusal, park-with-zero-taps and the live audit
schema.  ``subprocess.run`` is patched in every test that could reach the
transport; a test never touches a device.
"""

import contextlib
import hashlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np

from zerosail_driver import cli, config as config_module, policy
from zerosail_driver.constants import ADB_PATH, PINNED_SERIAL
from zerosail_driver.transport import (
    AdbTransport, Frame, FramesExhausted, TransportError)

CONSENT = {"live_taps": True, "live_serial": PINNED_SERIAL}
DEVICES_OUT = ("List of devices attached\n"
               "%s\tdevice\n" % PINNED_SERIAL).encode("ascii")


def _png_bytes(width=1024, height=768):
    image = np.zeros((height, width, 3), np.uint8)
    image[10:20, 10:20] = 255
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    return encoded.tobytes()


PNG = _png_bytes()


def _proc(stdout=b"", returncode=0, stderr=b""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class FakeAdb:
    """Stands in for subprocess.run; records argv and serves canned output."""

    def __init__(self, devices_out=DEVICES_OUT):
        self.calls = []
        self.kwargs = []
        self.devices_out = devices_out

    def __call__(self, argv, **kwargs):
        argv = list(argv)
        self.calls.append(argv)
        self.kwargs.append(dict(kwargs))
        if argv[0] != ADB_PATH:
            raise AssertionError("wrong adb executable: %r" % (argv,))
        args = argv[1:]
        if args == ["connect", PINNED_SERIAL]:
            return _proc(stdout=b"connected to %s\n" % PINNED_SERIAL.encode())
        if args == ["devices"]:
            return _proc(stdout=self.devices_out)
        if args == ["-s", PINNED_SERIAL, "exec-out", "screencap", "-p"]:
            return _proc(stdout=PNG)
        if args[:5] == ["-s", PINNED_SERIAL, "shell", "input", "tap"]:
            return _proc()
        raise AssertionError("unexpected adb command: %r" % (argv,))

    def tap_calls(self):
        return [call for call in self.calls if "tap" in call]


class TimeoutOnTapAdb(FakeAdb):
    """Raises subprocess.TimeoutExpired when one tap coordinate is sent."""

    def __init__(self, timeout_at):
        super().__init__()
        self.timeout_at = tuple(str(value) for value in timeout_at)

    def __call__(self, argv, **kwargs):
        argv = list(argv)
        if (len(argv) >= 8 and argv[4:6] == ["input", "tap"]
                and tuple(argv[6:8]) == self.timeout_at):
            self.calls.append(argv)
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))
        return super().__call__(argv, **kwargs)


class TimeoutOnScreencapAdb(FakeAdb):
    """Raises subprocess.TimeoutExpired on the Nth screencap."""

    def __init__(self, fail_on):
        super().__init__()
        self.fail_on = fail_on
        self.screencaps = 0

    def __call__(self, argv, **kwargs):
        argv = list(argv)
        if argv[1:] == ["-s", PINNED_SERIAL, "exec-out", "screencap", "-p"]:
            self.screencaps += 1
            if self.screencaps == self.fail_on:
                self.calls.append(argv)
                raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))
        return super().__call__(argv, **kwargs)


class TimeoutOnConnectAdb(FakeAdb):
    """Raises subprocess.TimeoutExpired for the adb connect call."""

    def __call__(self, argv, **kwargs):
        argv = list(argv)
        if argv[1:3] == ["connect", PINNED_SERIAL]:
            self.calls.append(argv)
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))
        return super().__call__(argv, **kwargs)


class ExhaustingTransport:
    """Transport stand-in whose second screencap runs out of replay frames."""

    is_dry_run = False
    serial = PINNED_SERIAL

    def __init__(self):
        self.screencaps = 0
        self.taps = []

    def connect(self):
        pass

    def screencap(self):
        self.screencaps += 1
        if self.screencaps >= 2:
            raise FramesExhausted("no recorded frames left")
        return Frame(np.zeros((768, 1024, 3), np.uint8), "fake://screen",
                     "a" * 64)

    def tap(self, x, y):
        self.taps.append((int(x), int(y)))

    def pull(self, remote, local, expected_sha256=None):
        raise AssertionError("pull is not used")


def _forbidden(*args, **kwargs):
    raise AssertionError("process spawn attempted: %r %r" % (args, kwargs))


class _State:
    """Minimal FrameState stand-in for detector injection."""

    def __init__(self, state):
        self.state = state
        self.detail = "stub"
        self.np_available = [False, False, False]
        self.np_gauge_means = [0.0, 0.0, 0.0]

    def scores_json(self):
        return {
            "attack": {"score": 0.0, "x": 0, "y": 0},
            "cards": [],
            "np_gauge_means": [0.0, 0.0, 0.0],
            "np_available": [False, False, False],
        }


class StubDetector:
    def __init__(self, state):
        self.state = state

    def detect(self, image, np_charge_threshold=55.0):
        return self.state


class SequenceDetector:
    """Returns scripted frame states in order; repeats the last one."""

    def __init__(self, states):
        self.states = list(states)
        self.calls = 0

    def detect(self, image, np_charge_threshold=55.0):
        state = self.states[min(self.calls, len(self.states) - 1)]
        self.calls += 1
        return state


def _write_config(tmp, **overrides):
    document = {"config_version": 1, "mode": "fixed-slot"}
    document.update(overrides)
    path = os.path.join(tmp, "config.json")
    with open(path, "w", encoding="ascii") as handle:
        json.dump(document, handle)
    return path


def _run_live(config_path, extra=()):
    out_dir = os.path.join(os.path.dirname(config_path), "out")
    argv = ["live", "--config", config_path, "--frames-out", out_dir,
            "--i-understand-live"] + list(extra)
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = cli.main(argv)
    return code, out_dir, stdout.getvalue(), stderr.getvalue()


def _read_audit(out_dir):
    with open(os.path.join(out_dir, "audit.jsonl"), "r", encoding="ascii") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class AdbDeviceGateTests(unittest.TestCase):
    """connect() = adb connect + exactly-one-pinned-device verification."""

    def _transport(self):
        return AdbTransport(CONSENT)

    def test_connect_sends_connect_then_devices(self):
        fake = FakeAdb()
        with mock.patch.object(subprocess, "run", fake):
            self._transport().connect()
        self.assertEqual(fake.calls, [
            [ADB_PATH, "connect", PINNED_SERIAL],
            [ADB_PATH, "devices"],
        ])

    def test_connect_fails_closed_when_serial_missing(self):
        fake = FakeAdb(devices_out=b"List of devices attached\n")
        with mock.patch.object(subprocess, "run", fake):
            with self.assertRaises(TransportError):
                self._transport().connect()

    def test_connect_fails_closed_on_wrong_serial(self):
        fake = FakeAdb(devices_out=b"List of devices attached\n127.0.0.1:5554\tdevice\n")
        with mock.patch.object(subprocess, "run", fake):
            with self.assertRaises(TransportError):
                self._transport().connect()

    def test_connect_fails_closed_on_multiple_devices(self):
        fake = FakeAdb(devices_out=(
            b"List of devices attached\n"
            b"127.0.0.1:5556\tdevice\n"
            b"emulator-5554\tdevice\n"))
        with mock.patch.object(subprocess, "run", fake):
            with self.assertRaises(TransportError):
                self._transport().connect()

    def test_connect_fails_closed_when_device_offline(self):
        fake = FakeAdb(devices_out=(
            b"List of devices attached\n127.0.0.1:5556\toffline\n"))
        with mock.patch.object(subprocess, "run", fake):
            with self.assertRaises(TransportError):
                self._transport().connect()

    def test_screencap_and_tap_argv(self):
        fake = FakeAdb()
        transport = self._transport()
        with mock.patch.object(subprocess, "run", fake):
            frame = transport.screencap()
            transport.tap(130, 520)
        self.assertEqual(fake.calls, [
            [ADB_PATH, "-s", PINNED_SERIAL, "exec-out", "screencap", "-p"],
            [ADB_PATH, "-s", PINNED_SERIAL, "shell", "input", "tap", "130", "520"],
        ])
        self.assertEqual(frame.raw, PNG)
        self.assertEqual(frame.sha256, hashlib.sha256(PNG).hexdigest())


class LiveRefusalTests(unittest.TestCase):
    """Fail-closed gates: no adb may run when a gate is closed."""

    def test_refuses_without_consent_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT)
            with mock.patch.object(subprocess, "run", _forbidden):
                with contextlib.redirect_stderr(io.StringIO()) as stderr:
                    code = cli.main(["live", "--config", path])
            self.assertEqual(code, 2)
            self.assertIn("--i-understand-live", stderr.getvalue())

    def test_refuses_without_config_consent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp)
            with mock.patch.object(subprocess, "run", _forbidden):
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 2)
            self.assertIn("consent.live_taps", stderr)
            self.assertFalse(os.path.exists(os.path.join(out_dir, "audit.jsonl")))

    def test_refuses_np_aware_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(
                tmp, mode="np-aware", consent=CONSENT,
                np={"enabled": True, "card_coord": [130, 520]})
            with mock.patch.object(subprocess, "run", _forbidden):
                code, _, _, stderr = _run_live(path)
            self.assertEqual(code, 2)
            self.assertIn("calibrated", stderr)

    def test_refuses_np_enabled_in_fixed_slot_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(
                tmp, consent=CONSENT,
                np={"enabled": True, "card_coord": [130, 520]})
            with mock.patch.object(subprocess, "run", _forbidden):
                code, _, _, stderr = _run_live(path)
            self.assertEqual(code, 2)
            self.assertIn("calibrated", stderr)

    def test_refuses_max_steps_below_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT)
            with mock.patch.object(subprocess, "run", _forbidden):
                code, _, _, stderr = _run_live(path, ["--max-steps", "0"])
            self.assertEqual(code, 2)
            self.assertIn("--max-steps", stderr)


class LiveRunTests(unittest.TestCase):
    """One-step live runs against a fully mocked adb and detector."""

    def test_one_step_taps_audits_and_saves_frame(self):
        fake = FakeAdb()
        detector = SequenceDetector([_State("CARD_SELECTION"),
                                     _State("ATTACK_READY")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT,
                                 tap_delay_ms=150, pre_attack_settle_ms=300,
                                 render_wait_ms=250)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector), \
                    mock.patch.object(time, "sleep") as sleep_mock:
                code, out_dir, stdout, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(fake.calls, [
                [ADB_PATH, "connect", PINNED_SERIAL],
                [ADB_PATH, "devices"],
                [ADB_PATH, "-s", PINNED_SERIAL, "exec-out", "screencap", "-p"],
                [ADB_PATH, "-s", PINNED_SERIAL, "shell", "input", "tap", "130", "520"],
                [ADB_PATH, "-s", PINNED_SERIAL, "shell", "input", "tap", "320", "520"],
                [ADB_PATH, "-s", PINNED_SERIAL, "shell", "input", "tap", "510", "520"],
                [ADB_PATH, "-s", PINNED_SERIAL, "exec-out", "screencap", "-p"],
                [ADB_PATH, "-s", PINNED_SERIAL, "shell", "input", "tap", "915", "590"],
            ])
            self.assertEqual([call.args[0] for call in sleep_mock.call_args_list],
                             [0.15, 0.15, 0.3, 0.25])

            records = _read_audit(out_dir)
            self.assertEqual(len(records), 1)
            record = records[0]
            self.assertEqual(record["seq"], 1)
            self.assertEqual(record["event"], "decision")
            self.assertEqual(record["mode"], "fixed-slot")
            self.assertFalse(record["dry_run"])
            self.assertTrue(record["live"])
            self.assertTrue(record["ts_utc"].endswith("Z"))
            self.assertEqual(record["frame"]["sha256"],
                             hashlib.sha256(PNG).hexdigest())
            self.assertEqual(record["frame"]["width"], 1024)
            self.assertEqual(record["frame"]["height"], 768)
            self.assertEqual(record["state"], "CARD_SELECTION")
            self.assertIn("scores", record)
            self.assertEqual(record["action"]["type"], "tap_sequence")
            self.assertEqual(record["action"]["taps"],
                             [[130, 520], [320, 520], [510, 520], [915, 590]])
            self.assertFalse(record["action"]["park"])
            self.assertEqual(record["device"], PINNED_SERIAL)
            self.assertEqual(record["render_wait_ms"], 250)
            self.assertEqual(record["tap_delay_ms"], 150)
            self.assertEqual(record["pre_attack_settle_ms"], 300)
            self.assertEqual(record["post_card_timeout_ms"], 45000)
            self.assertEqual(record["post_card_wait"]["polls"], 1)
            self.assertEqual(record["post_card_wait"]["last_state"],
                             "ATTACK_READY")

            saved = sorted(os.listdir(out_dir))
            self.assertEqual(len([n for n in saved if n.endswith(".png")]), 1)
            png_name = [n for n in saved if n.endswith(".png")][0]
            with open(os.path.join(out_dir, png_name), "rb") as handle:
                self.assertEqual(handle.read(), PNG)

            summary = json.loads(stdout)
            self.assertEqual(summary["result"]["steps"], 1)
            self.assertEqual(summary["result"]["taps"], 4)
            self.assertFalse(summary["result"]["parked"])
            self.assertEqual(summary["audit_lines"], 1)

    def test_tap_and_sleep_order_is_interleaved(self):
        events = []
        fake = FakeAdb()
        detector = SequenceDetector([_State("CARD_SELECTION"),
                                     _State("ATTACK_READY")])

        def run(argv, **kwargs):
            result = fake(argv, **kwargs)
            if "tap" in argv:
                events.append(("tap", int(argv[-2]), int(argv[-1])))
            return result

        def sleep(seconds):
            events.append(("sleep", seconds))

        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT,
                                 tap_delay_ms=200, pre_attack_settle_ms=1000,
                                 render_wait_ms=800)
            with mock.patch.object(subprocess, "run", run), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector), \
                    mock.patch.object(time, "sleep", side_effect=sleep):
                code, _, _, stderr = _run_live(path)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(events, [
            ("tap", 130, 520), ("sleep", 0.2),
            ("tap", 320, 520), ("sleep", 0.2),
            ("tap", 510, 520), ("sleep", 1.0),
            ("tap", 915, 590), ("sleep", 0.8),
        ])

    def test_default_config_timing_is_used_and_audited(self):
        fake = FakeAdb()
        detector = SequenceDetector([_State("CARD_SELECTION"),
                                     _State("ATTACK_READY")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector), \
                    mock.patch.object(time, "sleep") as sleep_mock:
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            self.assertEqual([call.args[0] for call in sleep_mock.call_args_list],
                             [0.2, 0.2, 1.0, 0.8])
            record = _read_audit(out_dir)[0]
            self.assertEqual(record["tap_delay_ms"], 200)
            self.assertEqual(record["pre_attack_settle_ms"], 1000)
            self.assertEqual(record["render_wait_ms"], 800)
            self.assertEqual(record["post_card_timeout_ms"], 45000)

    def test_post_card_poll_waits_for_attack_ready(self):
        fake = FakeAdb()
        detector = SequenceDetector([_State("CARD_SELECTION"),
                                     _State("CARD_SELECTION"),
                                     _State("ATTACK_READY")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT,
                                 tap_delay_ms=200, pre_attack_settle_ms=1000,
                                 render_wait_ms=800)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector), \
                    mock.patch.object(time, "sleep") as sleep_mock:
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(fake.tap_calls()[-1][-2:], ["915", "590"])
            self.assertEqual([call.args[0] for call in sleep_mock.call_args_list],
                             [0.2, 0.2, 1.0, 0.8, 0.8])
            record = _read_audit(out_dir)[0]
            self.assertFalse(record["action"]["park"])
            self.assertEqual(record["post_card_wait"]["polls"], 2)

    def test_post_card_poll_timeout_parks_after_cards(self):
        fake = FakeAdb()
        detector = SequenceDetector([_State("CARD_SELECTION")])
        # Virtual monotonic clock advanced only by the mocked sleep: the
        # post-card wait now runs on a wall-time deadline, so a no-op sleep
        # mock alone would never expire it.
        clock = [0.0]

        def fake_sleep(seconds):
            clock[0] += seconds

        def fake_monotonic():
            return clock[0]

        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT,
                                 tap_delay_ms=200, pre_attack_settle_ms=1000,
                                 render_wait_ms=800, post_card_timeout_ms=1600)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector), \
                    mock.patch.object(time, "sleep",
                                      side_effect=fake_sleep) as sleep_mock, \
                    mock.patch.object(time, "monotonic",
                                      side_effect=fake_monotonic):
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            tapped = [call[-2:] for call in fake.tap_calls()]
            self.assertEqual(tapped, [["130", "520"], ["320", "520"],
                                      ["510", "520"]])
            # The final poll sleep is clipped to the remaining budget
            # (1600 - 1000 settle = 600 ms) instead of a full 800 ms.
            sleeps = [call.args[0] for call in sleep_mock.call_args_list]
            self.assertEqual(len(sleeps), 4)
            for actual, expected in zip(sleeps, [0.2, 0.2, 1.0, 0.6]):
                self.assertAlmostEqual(actual, expected, places=9)
            record = _read_audit(out_dir)[0]
            self.assertTrue(record["action"]["park"])
            self.assertEqual(record["action"]["taps"],
                             [[130, 520], [320, 520], [510, 520]])
            self.assertIn("post-card wait", record["action"]["reason"])
            self.assertEqual(record["post_card_wait"]["polls"], 1)
            self.assertEqual(record["post_card_wait"]["elapsed_ms"], 1600)
            self.assertEqual(record["post_card_wait"]["last_state"],
                             "CARD_SELECTION")

    def test_adb_calls_are_bounded_by_the_configured_timeout(self):
        fake = FakeAdb()
        detector = StubDetector(_State("UNKNOWN"))
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT, render_wait_ms=0,
                                 adb_timeout_ms=1234)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector):
                code, _, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            self.assertTrue(fake.kwargs)
            for kwargs in fake.kwargs:
                self.assertEqual(kwargs["timeout"], 1.234)

    def test_screencap_timeout_parks_without_attack(self):
        # The poll's screencap times out: the step parks with the cards
        # already sent once and Attack is never dispatched.
        fake = TimeoutOnScreencapAdb(fail_on=2)
        detector = SequenceDetector([_State("CARD_SELECTION"),
                                     _State("ATTACK_READY")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT, render_wait_ms=0)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector):
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            record = _read_audit(out_dir)[0]
            self.assertTrue(record["action"]["park"])
            self.assertIn("transport error", record["action"]["reason"])
            self.assertIn("timed out",
                          record["post_card_wait"]["transport_error"])
            self.assertEqual(record["action"]["taps"],
                             [[130, 520], [320, 520], [510, 520]])
            self.assertNotIn(["915", "590"],
                             [call[-2:] for call in fake.tap_calls()])

    def test_card_tap_timeout_parks_without_attack(self):
        # The second card tap times out: the step parks, recording the
        # attempted taps, and Attack is never dispatched.
        fake = TimeoutOnTapAdb((320, 520))
        detector = SequenceDetector([_State("CARD_SELECTION")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT, tap_delay_ms=0)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector):
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            record = _read_audit(out_dir)[0]
            self.assertTrue(record["action"]["park"])
            self.assertIn("transport failure", record["action"]["reason"])
            # Attempted taps: the timed-out one has an unknown outcome.
            self.assertEqual(record["action"]["taps"],
                             [[130, 520], [320, 520]])
            self.assertEqual(
                [call for call in fake.calls if call[-2:] == ["915", "590"]],
                [])

    def test_attack_tap_timeout_parks_without_repeating_attack(self):
        # The Attack tap itself times out: park, record it as attempted,
        # and never dispatch a second Attack.
        fake = TimeoutOnTapAdb((915, 590))
        detector = SequenceDetector([_State("CARD_SELECTION"),
                                     _State("ATTACK_READY")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT, tap_delay_ms=0)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector):
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            record = _read_audit(out_dir)[0]
            self.assertTrue(record["action"]["park"])
            self.assertIn("transport failure", record["action"]["reason"])
            attack_calls = [call for call in fake.calls
                            if call[-2:] == ["915", "590"]]
            self.assertEqual(len(attack_calls), 1)
            self.assertEqual(record["action"]["taps"][-1], [915, 590])

    def test_replay_exhaustion_during_poll_exits_with_error(self):
        # Exhausted replay frames are a broken fixture, not a device
        # condition: the run exits 1 with an error instead of parking.
        transport = ExhaustingTransport()
        detector = SequenceDetector([_State("CARD_SELECTION")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT, render_wait_ms=0)
            with mock.patch("zerosail_driver.cli.AdbTransport",
                            return_value=transport), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector):
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 1)
            self.assertIn("ERROR:", stderr)
            self.assertIn("no recorded frames left", stderr)
            self.assertEqual(transport.taps,
                             [(130, 520), (320, 520), (510, 520)])
            self.assertEqual(_read_audit(out_dir), [])

    def test_connect_timeout_exits_with_error_code(self):
        # A timeout OUTSIDE the parking handler (during connect, before any
        # step) is a clean CLI error: exit 1, message on stderr, zero taps
        # and no audit records.
        fake = TimeoutOnConnectAdb()
        detector = SequenceDetector([_State("CARD_SELECTION")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector):
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 1)
            self.assertIn("ERROR:", stderr)
            self.assertIn("timed out", stderr)
            self.assertEqual(fake.tap_calls(), [])
            self.assertEqual(_read_audit(out_dir), [])

    def test_adb_launch_failure_exits_with_error_code(self):
        # A launch OSError (e.g. adb missing) is a clean CLI error, not a
        # traceback: exit 1, message on stderr, empty audit.
        def missing_adb(*args, **kwargs):
            raise FileNotFoundError(
                2, "The system cannot find the file specified")

        detector = SequenceDetector([_State("CARD_SELECTION")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT)
            with mock.patch.object(subprocess, "run", missing_adb), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector):
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 1)
            self.assertIn("ERROR:", stderr)
            self.assertIn("could not be launched", stderr)
            self.assertEqual(_read_audit(out_dir), [])

    def test_results_display_parks_when_dismissal_unconfigured(self):
        fake = FakeAdb()
        detector = SequenceDetector([_State("RESULTS_DISPLAY")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT, render_wait_ms=0)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector):
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(fake.tap_calls(), [])
            record = _read_audit(out_dir)[0]
            self.assertTrue(record["action"]["park"])
            self.assertIn("results display", record["action"]["reason"])

    def test_results_display_dismisses_once_then_honours_cap(self):
        fake = FakeAdb()
        detector = SequenceDetector([_State("RESULTS_DISPLAY")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(
                tmp, consent=CONSENT, render_wait_ms=0,
                results_dismiss={"enabled": True, "template": "synthetic.png",
                                 "coord": [512, 384], "max_taps": 1})
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector):
                code, out_dir, _, stderr = _run_live(path, ["--max-steps", "2"])
            self.assertEqual(code, 0, stderr)
            self.assertEqual([call[-2:] for call in fake.tap_calls()],
                             [["512", "384"]])
            records = _read_audit(out_dir)
            self.assertEqual(len(records), 2)
            self.assertEqual(records[0]["action"]["type"], "dismiss")
            self.assertFalse(records[0]["action"]["park"])
            self.assertTrue(records[1]["action"]["park"])
            self.assertIn("limit", records[1]["action"]["reason"])

    def test_park_on_unknown_emits_zero_taps(self):
        fake = FakeAdb()
        state = _State("UNKNOWN")
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT, render_wait_ms=0)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=StubDetector(state)), \
                    mock.patch.object(time, "sleep") as sleep_mock:
                code, out_dir, stdout, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(fake.tap_calls(), [])
            sleep_mock.assert_not_called()
            records = _read_audit(out_dir)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["action"]["type"], "park")
            self.assertEqual(records[0]["action"]["taps"], [])
            self.assertTrue(records[0]["action"]["park"])
            self.assertEqual(records[0]["frame"]["sha256"],
                             hashlib.sha256(PNG).hexdigest())
            summary = json.loads(stdout)
            self.assertTrue(summary["result"]["parked"])
            self.assertEqual(summary["result"]["park_step"], 1)
            self.assertEqual(summary["result"]["taps"], 0)

    def test_max_steps_stops_the_loop(self):
        fake = FakeAdb()
        detector = SequenceDetector([_State("CARD_SELECTION"),
                                     _State("ATTACK_READY"),
                                     _State("CARD_SELECTION"),
                                     _State("ATTACK_READY")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT,
                                 render_wait_ms=0, tap_delay_ms=0,
                                 pre_attack_settle_ms=0)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector):
                code, out_dir, _, stderr = _run_live(path, ["--max-steps", "2"])
            self.assertEqual(code, 0, stderr)
            screencaps = [c for c in fake.calls if "screencap" in c]
            self.assertEqual(len(screencaps), 4)
            self.assertEqual(len(fake.tap_calls()), 8)
            self.assertEqual(len(_read_audit(out_dir)), 2)

    def test_rogue_tap_coordinate_parks_instead_of_tapping(self):
        fake = FakeAdb()
        state = _State("CARD_SELECTION")
        rogue = policy.Action("tap_sequence", ((1, 1),), "rogue")
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT, render_wait_ms=0)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=StubDetector(state)), \
                    mock.patch("zerosail_driver.live.decide",
                               return_value=rogue):
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(fake.tap_calls(), [])
            record = _read_audit(out_dir)[0]
            self.assertTrue(record["action"]["park"])
            self.assertIn("outside the configured", record["action"]["reason"])

    def test_non_attack_final_tap_parks_with_zero_taps(self):
        fake = FakeAdb()
        state = _State("CARD_SELECTION")
        bad = policy.Action(
            "tap_sequence", ((130, 520), (320, 520), (510, 520)),
            "stub: sequence without an attack tap")
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=StubDetector(state)), \
                    mock.patch("zerosail_driver.live.decide", return_value=bad), \
                    mock.patch.object(time, "sleep") as sleep_mock:
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(fake.tap_calls(), [])
            sleep_mock.assert_not_called()
            record = _read_audit(out_dir)[0]
            self.assertTrue(record["action"]["park"])
            self.assertEqual(record["action"]["taps"], [])
            self.assertIn("Attack coordinate", record["action"]["reason"])

    def test_custom_attack_coordinate_gets_the_settle(self):
        fake = FakeAdb()
        detector = SequenceDetector([_State("CARD_SELECTION"),
                                     _State("ATTACK_READY")])
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT,
                                 cards={"attack_coord": [900, 600]},
                                 tap_delay_ms=100, pre_attack_settle_ms=500,
                                 render_wait_ms=0)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=detector), \
                    mock.patch.object(time, "sleep") as sleep_mock:
                code, out_dir, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(fake.tap_calls()[-1][-2:], ["900", "600"])
            self.assertEqual([call.args[0] for call in sleep_mock.call_args_list],
                             [0.1, 0.1, 0.5])
            self.assertFalse(_read_audit(out_dir)[0]["action"]["park"])

    def test_single_tap_sequence_gets_no_settle(self):
        fake = FakeAdb()
        state = _State("CARD_SELECTION")
        single = policy.Action("tap_sequence", ((915, 590),), "single attack tap")
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_config(tmp, consent=CONSENT, render_wait_ms=0)
            with mock.patch.object(subprocess, "run", fake), \
                    mock.patch("zerosail_driver.cli.Detector",
                               return_value=StubDetector(state)), \
                    mock.patch("zerosail_driver.live.decide",
                               return_value=single), \
                    mock.patch.object(time, "sleep") as sleep_mock:
                code, _, _, stderr = _run_live(path)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(len(fake.tap_calls()), 1)
            sleep_mock.assert_not_called()


class PolicyAttackLastTests(unittest.TestCase):
    """Policy tap sequences must end with the configured Attack coordinate."""

    def test_fixed_slot_sequence_ends_with_attack_coord(self):
        cfg = config_module.default_config()
        action = policy.decide(_State("CARD_SELECTION"), cfg, 1)
        self.assertFalse(action.park)
        self.assertEqual(len(action.taps), 4)
        self.assertEqual(action.taps[-1], tuple(cfg["cards"]["attack_coord"]))

    def test_np_aware_sequence_ends_with_attack_coord(self):
        cfg = config_module.validate_config({
            "config_version": 1, "mode": "np-aware",
            "np": {"enabled": True, "wave": 1, "card_coord": [130, 520]}})
        state = _State("CARD_SELECTION")
        state.np_available = [True, True, True]
        action = policy.decide(state, cfg, 1)
        self.assertFalse(action.park)
        self.assertEqual(len(action.taps), 4)
        self.assertEqual(action.taps[-1], tuple(cfg["cards"]["attack_coord"]))

    def test_results_display_policy_parks_or_dismisses(self):
        state = _State("RESULTS_DISPLAY")
        cfg = config_module.default_config()
        action = policy.decide(state, cfg, 1)
        self.assertTrue(action.park)
        self.assertEqual(action.taps, ())
        cfg["results_dismiss"] = {"enabled": True, "template": "x.png",
                                  "coord": [512, 384], "max_taps": 1}
        action = policy.decide(state, cfg, 1)
        self.assertFalse(action.park)
        self.assertEqual(action.kind, "dismiss")
        self.assertEqual(action.taps, ((512, 384),))


class NoLiveDuringDryRunOrSelftestTests(unittest.TestCase):
    """dryrun and selftest must never reach the live command."""

    def test_dryrun_does_not_execute_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            frame = os.path.join(tmp, "blank.png")
            cv2.imwrite(frame, np.zeros((768, 1024, 3), np.uint8))
            config_path = _write_config(tmp)
            out_dir = os.path.join(tmp, "dry")
            with mock.patch.object(subprocess, "run", _forbidden), \
                    mock.patch("zerosail_driver.cli.cmd_live",
                               side_effect=AssertionError("live ran")) as live_mock:
                code = cli.main(["dryrun", "--frames", frame,
                                 "--config", config_path, "--out", out_dir])
            self.assertEqual(code, 0)
            live_mock.assert_not_called()
            with open(os.path.join(out_dir, "audit.jsonl"),
                      "r", encoding="ascii") as handle:
                records = [json.loads(line) for line in handle if line.strip()]
            self.assertEqual(len(records), 1)
            self.assertTrue(records[0]["dry_run"])
            self.assertFalse(records[0]["live"])

    def test_selftest_does_not_execute_live(self):
        fake_result = SimpleNamespace(wasSuccessful=lambda: True)
        with mock.patch("zerosail_driver.cli.cmd_live",
                        side_effect=AssertionError("live ran")) as live_mock, \
                mock.patch("unittest.TextTestRunner.run",
                           return_value=fake_result):
            code = cli.main(["selftest"])
        self.assertEqual(code, 0)
        live_mock.assert_not_called()

    def test_parser_never_dispatches_dryrun_or_selftest_to_live(self):
        parser = cli.build_parser()
        dry = parser.parse_args(["dryrun", "--frames", "x",
                                 "--config", "y", "--out", "z"])
        self.assertIs(dry.func, cli.cmd_dryrun)
        selftest = parser.parse_args(["selftest"])
        self.assertIs(selftest.func, cli.cmd_selftest)


if __name__ == "__main__":
    unittest.main()
