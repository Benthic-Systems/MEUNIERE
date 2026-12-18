"""Driver lifecycle: consume frames, decide, act, log.

The driver is transport-agnostic.  With DryRunTransport it replays
recorded frames and records taps in memory; nothing is spawned.

Pacing scope: the only supported CLI path that constructs ``Driver`` is
``dryrun`` with ``DryRunTransport`` (``is_dry_run`` true), which never
sleeps.  The non-dry-run branch below shares the configured
``tap_delay_ms`` field (default 200, the same field the live command
uses) for backward compatibility: a library user who calls ``Driver``
directly with a non-dry-run transport gets that configured delay between
taps.
"""

import time
from dataclasses import dataclass, field

import cv2

from . import detection, policy
from .audit import decision_record
from .transport import FramesExhausted


@dataclass
class DriverResult:
    frames_processed: int = 0
    taps: int = 0
    parked: bool = False
    park_seq: int = None
    park_frame: str = None
    park_reason: str = None
    states: dict = field(default_factory=dict)

    def to_json(self):
        return {
            "frames_processed": self.frames_processed,
            "taps": self.taps,
            "parked": self.parked,
            "park_seq": self.park_seq,
            "park_frame": self.park_frame,
            "park_reason": self.park_reason,
            "states": dict(sorted(self.states.items())),
        }


class Driver:
    """Frame loop: detect, decide, tap, audit."""

    def __init__(self, config, transport, detector, audit_log,
                 decision_dir=None):
        self.config = config
        self.transport = transport
        self.detector = detector
        self.audit = audit_log
        self.decision_dir = decision_dir
        self.waves = policy.WaveTracker(config["wave"])

    def run(self):
        self.transport.connect()
        result = DriverResult()
        seq = 0
        turn = 1
        while True:
            try:
                frame = self.transport.screencap()
            except FramesExhausted:
                break
            seq += 1
            state = self.detector.detect(
                frame.image,
                np_charge_threshold=self.config["np"]["charge_threshold"])
            result.states[state.state] = result.states.get(state.state, 0) + 1
            wave = None
            try:
                wave = self.waves.current(frame.source)
            except policy.WaveError as exc:
                action = policy.park_action(str(exc))
            else:
                action = policy.decide(state, self.config, wave)

            for x, y in action.taps:
                self.transport.tap(x, y)
                if not self.transport.is_dry_run and self.config["tap_delay_ms"]:
                    time.sleep(self.config["tap_delay_ms"] / 1000.0)

            self.audit.write(decision_record(
                seq=seq, mode=self.config["mode"],
                dry_run=self.transport.is_dry_run, frame=frame,
                state=state, action=action, wave=wave, turn=turn))

            if self.decision_dir is not None:
                self._save_decision(frame, state, action, seq)

            result.frames_processed = seq
            result.taps += len(action.taps)
            if action.park:
                result.parked = True
                result.park_seq = seq
                result.park_frame = frame.source
                result.park_reason = action.reason
                break
            if action.taps and action.kind != "dismiss":
                # A dismissal is not an attack, and a turn counts only
                # once the Attack tap has actually been emitted as the
                # final tap of the sequence.
                if tuple(action.taps[-1]) == tuple(
                        self.config["cards"]["attack_coord"]):
                    self.waves.note_attack()
                    turn += 1
        return result

    def _save_decision(self, frame, state, action, seq):
        image = frame.image.copy()
        if state.attack_present:
            cv2.rectangle(image, (state.attack.x, state.attack.y),
                          (state.attack.x + 40, state.attack.y + 34), (0, 255, 0), 2)
        for card in state.cards:
            x1, y1, x2, y2 = detection.card_badge_rect(card.slot)
            colour = (0, 255, 255) if card.color else (0, 0, 255)
            cv2.rectangle(image, (x1, y1), (x2, y2), colour, 1)
            label = "%s %.4f" % (card.color or "-", card.color_match.score)
            cv2.putText(image, label, (x1, max(10, y1 - 4)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, colour, 1, cv2.LINE_AA)
        for index, (x, y) in enumerate(action.taps):
            cv2.drawMarker(image, (x, y), (255, 0, 255), cv2.MARKER_CROSS, 18, 2)
            cv2.putText(image, str(index + 1), (x + 8, y - 8),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 0, 255), 1, cv2.LINE_AA)
        header = "%04d %s" % (seq, state.state)
        if action.park:
            header += " PARK"
        cv2.putText(image, header, (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    (255, 255, 255), 2, cv2.LINE_AA)
        path = "%s/%04d_%s.png" % (self.decision_dir.rstrip("/\\"), seq, state.state)
        cv2.imwrite(path, image, [cv2.IMWRITE_PNG_COMPRESSION, 9])
        return path
