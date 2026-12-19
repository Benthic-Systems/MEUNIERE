"""Transport tests: replay transport real behaviour, adb transport refusal
and command construction without ever spawning a process."""

import os
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np

from zerosail_driver.transport import (
    AdbTransport, DryRunTransport, FramesExhausted, TransportError,
    TransportRefused, sha256_bytes)


def _write_png(path, value=7):
    image = np.full((768, 1024, 3), value, np.uint8)
    cv2.imwrite(path, image)
    return image


class DryRunTransportTests(unittest.TestCase):

    def test_reads_frames_in_order_and_records_taps(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = os.path.join(tmp, "a.png")
            second = os.path.join(tmp, "b.png")
            _write_png(first, 7)
            _write_png(second, 9)
            transport = DryRunTransport([first, second])
            transport.connect()
            self.assertTrue(transport.is_dry_run)
            frame_a = transport.screencap()
            frame_b = transport.screencap()
            with open(first, "rb") as handle:
                expected_sha = sha256_bytes(handle.read())
            self.assertEqual(frame_a.source, first)
            self.assertEqual(frame_a.sha256, expected_sha)
            self.assertNotEqual(frame_a.sha256, frame_b.sha256)
            self.assertEqual(int(frame_b.image[0, 0, 0]), 9)
            transport.tap(130, 520)
            transport.tap(320, 520)
            self.assertEqual(transport.recorded_taps, [(130, 520), (320, 520)])
            with self.assertRaises(FramesExhausted):
                transport.screencap()

    def test_pull_is_byte_exact_and_hash_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "source.bin")
            data = bytes(range(256))
            with open(source, "wb") as handle:
                handle.write(data)
            transport = DryRunTransport([])
            target = os.path.join(tmp, "out", "copy.bin")
            digest = transport.pull(source, target, expected_sha256=sha256_bytes(data))
            self.assertEqual(digest, sha256_bytes(data))
            with open(target, "rb") as handle:
                self.assertEqual(handle.read(), data)
            with self.assertRaises(TransportError):
                transport.pull(source, target, expected_sha256="0" * 64)


class AdbTransportTests(unittest.TestCase):

    def test_refuses_without_consent(self):
        with self.assertRaises(TransportRefused):
            AdbTransport({"live_taps": False, "live_serial": None})

    def test_refuses_wrong_serial(self):
        with self.assertRaises(TransportRefused):
            AdbTransport({"live_taps": True, "live_serial": "127.0.0.1:5554"})

    def test_command_construction_without_spawning(self):
        transport = AdbTransport({"live_taps": True,
                                  "live_serial": "127.0.0.1:5556"})
        calls = []

        def fake_run(args):
            calls.append(list(args))
            if list(args) == ["devices"]:
                return b"List of devices attached\n127.0.0.1:5556\tdevice\n"
            return b""

        transport._run = fake_run
        transport.connect()
        transport.tap(1, 2)
        self.assertEqual(calls, [
            ["connect", "127.0.0.1:5556"],
            ["devices"],
            ["-s", "127.0.0.1:5556", "shell", "input", "tap", "1", "2"],
        ])

        ok, png = cv2.imencode(".png", np.zeros((4, 4, 3), np.uint8))
        self.assertTrue(ok)
        transport._run = lambda args: png.tobytes()
        frame = transport.screencap()
        self.assertEqual(frame.image.shape, (4, 4, 3))

        transport._run = lambda args: b"payload"
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "pulled.bin")
            digest = transport.pull("/data/local/tmp/x", target)
            with open(target, "rb") as handle:
                self.assertEqual(handle.read(), b"payload")
            self.assertEqual(digest, sha256_bytes(b"payload"))


class AdbTransportTimeoutTests(unittest.TestCase):
    """Every adb call is bounded; subprocess is mocked, nothing spawns."""

    CONSENT = {"live_taps": True, "live_serial": "127.0.0.1:5556"}

    def _transport(self, timeout_ms=30000):
        return AdbTransport(self.CONSENT, adb_path="adb",
                            timeout_ms=timeout_ms)

    def test_timeout_is_forwarded_to_the_subprocess(self):
        transport = self._transport(timeout_ms=1234)
        with mock.patch("subprocess.run") as run:
            run.return_value = SimpleNamespace(
                returncode=0, stdout=b"ok", stderr=b"")
            self.assertEqual(transport._run(["devices"]), b"ok")
        argv, kwargs = run.call_args
        self.assertEqual(argv[0], ["adb", "devices"])
        self.assertEqual(kwargs["timeout"], 1.234)
        self.assertTrue(kwargs["capture_output"])
        self.assertFalse(kwargs["check"])

    def test_timeout_expired_becomes_transport_error_with_diagnostics(self):
        transport = self._transport(timeout_ms=500)
        expired = subprocess.TimeoutExpired(
            ["adb", "devices"], 0.5, output=b"partial",
            stderr=b"adb: device still connecting")
        with mock.patch("subprocess.run", side_effect=expired):
            with self.assertRaises(TransportError) as raised:
                transport._run(["devices"])
        message = str(raised.exception)
        self.assertIn("timed out after 500 ms", message)
        self.assertIn("devices", message)
        self.assertIn("device still connecting", message)

    def test_timeout_diagnostics_are_bounded_and_single_line(self):
        # A timed-out screencap can leave a large partial PNG in stdout;
        # the error message (also written to the audit log) must stay
        # short and on one line.
        transport = self._transport(timeout_ms=500)
        blob = b"\x89PNG\r\n" + b"x" * (512 * 1024)
        expired = subprocess.TimeoutExpired(
            ["adb", "exec-out", "screencap", "-p"], 0.5, output=blob)
        with mock.patch("subprocess.run", side_effect=expired):
            with self.assertRaises(TransportError) as raised:
                transport._run(["exec-out", "screencap", "-p"])
        message = str(raised.exception)
        self.assertIn("timed out after 500 ms", message)
        self.assertLess(len(message), 400)
        self.assertNotIn("\n", message)

    def test_nonzero_exit_is_still_a_transport_error(self):
        transport = self._transport()
        with mock.patch("subprocess.run") as run:
            run.return_value = SimpleNamespace(
                returncode=1, stdout=b"", stderr=b"no devices")
            with self.assertRaises(TransportError) as raised:
                transport._run(["devices"])
        self.assertIn("no devices", str(raised.exception))

    def test_invalid_timeout_is_rejected(self):
        for bad in (0, -1, True, 1.5, "30000", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    AdbTransport(self.CONSENT, timeout_ms=bad)


class AdbTransportLaunchFailureTests(unittest.TestCase):
    """A failed process launch is a TransportError; nothing spawns."""

    CONSENT = {"live_taps": True, "live_serial": "127.0.0.1:5556"}

    def _transport(self, timeout_ms=30000):
        return AdbTransport(self.CONSENT, adb_path="missing-adb",
                            timeout_ms=timeout_ms)

    def test_oserror_becomes_transport_error_with_diagnostics(self):
        for exc in (FileNotFoundError(
                        2, "The system cannot find the file specified"),
                    PermissionError(13, "Access is denied"),
                    OSError(8, "Exec format error")):
            with self.subTest(exc=type(exc).__name__):
                with mock.patch("subprocess.run", side_effect=exc):
                    with self.assertRaises(TransportError) as raised:
                        self._transport()._run(["devices"])
                message = str(raised.exception)
                self.assertIn("could not be launched", message)
                self.assertIn("missing-adb", message)
                self.assertIn("devices", message)
                self.assertIn(type(exc).__name__, message)

    def test_timeout_expired_handling_is_preserved(self):
        # The OSError conversion must not change the merged timeout path:
        # TimeoutExpired still becomes a TransportError with diagnostics.
        transport = self._transport(timeout_ms=500)
        expired = subprocess.TimeoutExpired(
            ["adb", "devices"], 0.5, stderr=b"still connecting")
        with mock.patch("subprocess.run", side_effect=expired):
            with self.assertRaises(TransportError) as raised:
                transport._run(["devices"])
        message = str(raised.exception)
        self.assertIn("timed out after 500 ms", message)
        self.assertIn("still connecting", message)

    def test_subprocess_options_are_unchanged(self):
        transport = self._transport()
        with mock.patch("subprocess.run") as run:
            run.return_value = SimpleNamespace(
                returncode=0, stdout=b"ok", stderr=b"")
            self.assertEqual(transport._run(["devices"]), b"ok")
        argv, kwargs = run.call_args
        self.assertEqual(argv[0], ["missing-adb", "devices"])
        self.assertEqual(kwargs, {"capture_output": True, "check": False,
                                  "timeout": 30.0})


if __name__ == "__main__":
    unittest.main()
