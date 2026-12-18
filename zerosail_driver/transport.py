"""Transport layer: the only place that may spawn a process.

Two implementations exist:

* ``AdbTransport`` wraps the pinned adb binary for the ZEROSAIL guest.
  Only the ``live`` CLI command constructs it, and only after the config
  consent gates and the explicit ``--i-understand-live`` flag are open.
* ``DryRunTransport`` replays recorded frames from disk and records taps
  in memory.  It spawns nothing.

Nothing in this module reads account files or credentials.
"""

import abc
import hashlib
import os

import cv2
import numpy as np

from .constants import ADB_PATH, ADB_TIMEOUT_MS, PINNED_SERIAL


# Longest slice of captured output quoted in a timeout error.  A timed-out
# screencap can leave hundreds of KB of partial PNG in stdout, which must
# not end up in the error message (and from there in the audit log).
_TIMEOUT_DETAIL_LIMIT = 200


class TransportError(RuntimeError):
    """Raised on transport failures."""


class FramesExhausted(TransportError):
    """Raised by DryRunTransport when the recorded frame list is used up."""


class TransportRefused(TransportError):
    """Raised when consent gates are closed."""


class Frame:
    """One captured frame plus its provenance.

    ``raw`` keeps the original encoded bytes (PNG) when the transport has
    them, so a live run can save frames byte-exactly.
    """

    __slots__ = ("image", "source", "sha256", "raw")

    def __init__(self, image, source, sha256, raw=None):
        self.image = image
        self.source = source
        self.sha256 = sha256
        self.raw = raw

    def __repr__(self):
        return "Frame(source=%r, sha256=%r, shape=%r)" % (
            self.source, self.sha256, getattr(self.image, "shape", None))


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


class Transport(abc.ABC):
    """Interface used by the driver.  Never executes adb in dry runs."""

    is_dry_run = True

    @abc.abstractmethod
    def connect(self):
        """Prepare the transport (adb connect, or a no-op for replay)."""

    @abc.abstractmethod
    def screencap(self):
        """Return the next Frame."""

    @abc.abstractmethod
    def tap(self, x, y):
        """Record or perform one tap."""

    @abc.abstractmethod
    def pull(self, remote, local, expected_sha256=None):
        """Copy remote bytes to local byte-exactly and return the hash."""

    @property
    def recorded_taps(self):
        return []


class DryRunTransport(Transport):
    """Replay recorded frames; record taps; never spawn a process."""

    is_dry_run = True

    def __init__(self, frame_paths):
        self._frames = [str(p) for p in frame_paths]
        self._index = 0
        self._taps = []
        self._pulls = []
        self.connected = False

    def connect(self):
        self.connected = True

    def screencap(self):
        if self._index >= len(self._frames):
            raise FramesExhausted("no recorded frames left")
        path = self._frames[self._index]
        self._index += 1
        with open(path, "rb") as handle:
            data = handle.read()
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise TransportError("cannot decode recorded frame %r" % path)
        return Frame(image, path, sha256_bytes(data), raw=data)

    def tap(self, x, y):
        self._taps.append((int(x), int(y)))

    def pull(self, remote, local, expected_sha256=None):
        # Replay stand-in: the "remote" bytes are read from the local
        # recorded copy, then written byte-exactly to the destination.
        with open(remote, "rb") as handle:
            data = handle.read()
        actual = sha256_bytes(data)
        if expected_sha256 is not None and actual != expected_sha256:
            raise TransportError("pull hash mismatch for %r: %s != %s"
                                 % (remote, actual, expected_sha256))
        directory = os.path.dirname(os.path.abspath(local))
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(local, "wb") as handle:
            handle.write(data)
        self._pulls.append((remote, local, actual))
        return actual

    @property
    def recorded_taps(self):
        return list(self._taps)

    @property
    def recorded_pulls(self):
        return list(self._pulls)


class AdbTransport(Transport):
    """Pinned adb wrapper for the ZEROSAIL guest.

    This is the only class in the package that may spawn a process, and
    only after the config consent gates are open.  ``connect`` first runs
    ``adb connect <serial>`` and then refuses to continue unless
    ``adb devices`` lists exactly the pinned serial in state ``device``.
    Every adb call is bounded by ``timeout_ms``; a call that exceeds it is
    killed by ``subprocess.run`` and reported as ``TransportError``.
    """

    is_dry_run = False

    def __init__(self, consent, adb_path=ADB_PATH, serial=PINNED_SERIAL,
                 timeout_ms=ADB_TIMEOUT_MS):
        if not consent.get("live_taps"):
            raise TransportRefused("consent.live_taps is false; refusing to use adb")
        if consent.get("live_serial") != serial:
            raise TransportRefused("consent.live_serial must be %r" % serial)
        if (not isinstance(timeout_ms, int) or isinstance(timeout_ms, bool)
                or timeout_ms < 1):
            raise ValueError("timeout_ms must be an integer >= 1")
        self.adb_path = adb_path
        self.serial = serial
        self.timeout_ms = timeout_ms

    def _run(self, args):
        # Local import: only the live transport may ever spawn a process.
        import subprocess
        try:
            proc = subprocess.run([self.adb_path] + list(args),
                                  capture_output=True, check=False,
                                  timeout=self.timeout_ms / 1000.0)
        except subprocess.TimeoutExpired as exc:
            # subprocess.run kills the direct child on timeout, but it
            # cannot reap anything that child spawned.  Report the
            # command, the budget and whatever output was captured.
            detail = ""
            for stream in (exc.stderr, exc.stdout):
                if stream:
                    text = (stream.decode("utf-8", "replace")
                            if isinstance(stream, bytes) else str(stream))
                    # One line, bounded: binary capture output can be huge.
                    text = " ".join(text.split())
                    if len(text) > _TIMEOUT_DETAIL_LIMIT:
                        text = text[:_TIMEOUT_DETAIL_LIMIT] + "..."
                    detail = ": " + text
                    break
            raise TransportError(
                "adb %s timed out after %d ms%s"
                % (" ".join(args), self.timeout_ms, detail)) from exc
        except OSError as exc:
            # The adb process could not even be launched (missing binary,
            # permission, exec format...).  That is a transport failure to
            # report with the executable path, not a driver crash.  Only
            # OSError is converted; the TimeoutExpired handling above is
            # unchanged.
            raise TransportError(
                "adb %s could not be launched from %r (%s: %s)"
                % (" ".join(args), self.adb_path,
                   type(exc).__name__, exc)) from exc
        if proc.returncode != 0:
            raise TransportError("adb %s failed (%d): %s" % (
                " ".join(args), proc.returncode,
                proc.stderr.decode("utf-8", "replace").strip()))
        return proc.stdout

    def list_devices(self):
        """Return ``[(serial, state), ...]`` from ``adb devices``."""
        output = self._run(["devices"]).decode("utf-8", "replace")
        entries = []
        for line in output.splitlines():
            line = line.strip()
            if not line or line.startswith("List of devices") or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                entries.append((parts[0], parts[1]))
        return entries

    def verify_single_device(self):
        """Fail closed unless exactly the pinned serial is attached."""
        entries = self.list_devices()
        serials = sorted(serial for serial, _ in entries)
        if serials != [self.serial]:
            raise TransportError(
                "adb devices must list exactly %r; got %r"
                % (self.serial, serials))
        state = entries[0][1]
        if state != "device":
            raise TransportError(
                "adb device %r is in state %r, not 'device'"
                % (self.serial, state))

    def connect(self):
        self._run(["connect", self.serial])
        self.verify_single_device()

    def screencap(self):
        png = self._run(["-s", self.serial, "exec-out", "screencap", "-p"])
        image = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise TransportError("cannot decode screencap from adb")
        return Frame(image, "adb://%s/screencap" % self.serial,
                     sha256_bytes(png), raw=png)

    def tap(self, x, y):
        self._run(["-s", self.serial, "shell", "input", "tap", str(int(x)), str(int(y))])

    def pull(self, remote, local, expected_sha256=None):
        data = self._run(["-s", self.serial, "exec-out", "cat", remote])
        actual = sha256_bytes(data)
        if expected_sha256 is not None and actual != expected_sha256:
            raise TransportError("pull hash mismatch for %r: %s != %s"
                                 % (remote, actual, expected_sha256))
        directory = os.path.dirname(os.path.abspath(local))
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(local, "wb") as handle:
            handle.write(data)
        return actual
