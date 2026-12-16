"""Transport tests: replay transport real behaviour, adb transport refusal
and command construction without ever spawning a process."""

import os
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
