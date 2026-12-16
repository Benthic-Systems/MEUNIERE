"""Structured JSONL audit logging.

Every processed frame produces exactly one JSONL record with the host UTC
timestamp, the frame hash, the detected state with per-template match
scores, the chosen action, tap coordinates and the dry-run/live marker.
Unlike release FGA, per-action logging is never suppressed.

The driver only ever reads screenshots and its own templates.  No
credential or account data is read, logged or hashed here.
"""

import hashlib
import json
from datetime import datetime, timezone


def utc_now_iso():
    """Host UTC timestamp, millisecond precision, trailing Z."""
    return (datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"))


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class AuditLog:
    """Append-only JSONL writer with ASCII-only, key-sorted records."""

    def __init__(self, path, dry_run):
        self.path = path
        self.dry_run = bool(dry_run)
        self.count = 0
        self._handle = open(path, "w", encoding="ascii", newline="\n")

    def write(self, record):
        line = json.dumps(record, sort_keys=True, ensure_ascii=True,
                          separators=(",", ":"))
        if not line.isascii():
            raise ValueError("audit record is not ASCII")
        self._handle.write(line + "\n")
        self._handle.flush()
        self.count += 1

    def close(self):
        if not self._handle.closed:
            self._handle.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()
        return False


def decision_record(seq, mode, dry_run, frame, state, action, wave, turn,
                    extra=None):
    """Build one audit record for a processed frame."""
    record = {
        "seq": seq,
        "ts_utc": utc_now_iso(),
        "event": "decision",
        "mode": mode,
        "dry_run": bool(dry_run),
        "live": not dry_run,
        "frame": {
            "path": frame.source,
            "sha256": frame.sha256,
            "width": int(frame.image.shape[1]),
            "height": int(frame.image.shape[0]),
        },
        "state": state.state,
        "state_detail": state.detail,
        "scores": state.scores_json(),
        "wave": wave,
        "turn": turn,
        "action": {
            "type": action.kind,
            "taps": [list(tap) for tap in action.taps],
            "reason": action.reason,
            "park": bool(action.park),
        },
    }
    if extra:
        record.update(extra)
    return record
