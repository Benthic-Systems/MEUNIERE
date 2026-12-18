"""Live command session: drive the current guest over pinned adb.

This module is the only orchestrator of a live run.  It is deliberately
strict:

* Consent is required twice: the explicit ``--i-understand-live`` CLI flag
  and the config gates ``consent.live_taps=true`` plus
  ``consent.live_serial="127.0.0.1:5556"``.  Any missing gate refuses the
  run before adb is touched.
* ``np-aware`` (or ``np.enabled``) is refused live: NP-charged detection is
  not calibrated (no charged frame exists in the evidence, threshold 55 is
  inherited from FGO-py and the uncharged gauge has read up to 54.94).
* Every tap must be one of the configured card slots, the Attack button or
  the NP card coordinate.  Anything else parks instead of tapping.
* An unrecognised frame parks with the frame hash and zero taps.
* Card taps are paced by ``tap_delay_ms`` and sent at most once.  The
  Attack tap is bridged: after the last card tap the session waits
  ``pre_attack_settle_ms``, polls (screencap + detect) every
  ``render_wait_ms``, bounded by a ``post_card_timeout_ms`` monotonic
  deadline that includes the settle and the processing time, until the
  screen is strictly ATTACK_READY, taps Attack only then, and afterwards waits
  ``render_wait_ms`` for the next screen.  A tap sequence whose final tap
  is not the configured Attack coordinate parks with zero taps.
* When ``marker_confirm.enabled`` is set, the same poll additionally
  requires a fresh, unambiguous 1st/2nd/3rd badge match on the configured
  card order.  Freshness is judged against the marker observation of the
  frame captured before the card taps; a None or unreadable baseline is
  UNKNOWN and can never authorize Attack.  Any frame that positively
  contradicts the expected badges (stale/ambiguous/duplicate/wrong-slot/
  invalid order) revokes a previous match, and an UNKNOWN screen also
  revokes it - only ``missing``/``unreadable`` (mere absence of evidence)
  keep polling.  On timeout the step parks with the cards already sent
  once - it never taps them again.  Observations come from an injected
  ``marker_detect.MarkerDetector`` (the CLI constructs none); no real
  badge recognizer exists yet, so this gate defaults OFF and can only be
  exercised with explicitly injected offline fixtures.
* An optional results-display template (``results_dismiss.template``) gives
  the chain-bonus results screen its own state.  It is never treated as card
  selection or attack-ready: the step takes at most one configured,
  allowlisted dismissal tap (bounded by ``results_dismiss.max_taps`` per
  run) or parks.  The template and coordinate are UNVALIDATED.

Nothing here reads account files, credentials or save contents.
"""

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import marker_confirm, marker_detect
from .audit import decision_record
from .constants import PINNED_SERIAL
from .detection import STATE_ATTACK_READY, STATE_UNKNOWN
from .policy import Action, WaveError, WaveTracker, decide, park_action
from .transport import FramesExhausted, TransportError


class LiveRefused(RuntimeError):
    """Raised when a live run is refused before adb is touched."""


def check_live_preconditions(cfg, consent_flag):
    """Fail closed unless every live gate is open.

    Raises ``LiveRefused`` with an explanatory message.  Never touches adb.
    """
    if not consent_flag:
        raise LiveRefused(
            "the explicit --i-understand-live flag is required for a live run")
    if not cfg["consent"]["live_taps"]:
        raise LiveRefused(
            "consent.live_taps is false in the config; refusing to run live")
    if cfg["consent"]["live_serial"] != PINNED_SERIAL:
        raise LiveRefused(
            "consent.live_serial must be %r in the config; got %r"
            % (PINNED_SERIAL, cfg["consent"]["live_serial"]))
    if cfg["mode"] == "np-aware" or cfg["np"]["enabled"]:
        raise LiveRefused(
            "np-aware live mode is refused until NP-charged detection is "
            "calibrated: no charged frame exists in the evidence and "
            "np.charge_threshold %.1f is uncalibrated (an uncharged gauge has "
            "read up to 54.94). Only fixed-slot may run live."
            % float(cfg["np"]["charge_threshold"]))


def allowed_tap_points(cfg):
    """The only coordinates a live run may ever tap."""
    points = {tuple(point) for point in cfg["cards"]["slot_coords"]}
    points.add(tuple(cfg["cards"]["attack_coord"]))
    if cfg["np"]["card_coord"] is not None:
        points.add(tuple(cfg["np"]["card_coord"]))
    if cfg["results_dismiss"]["coord"] is not None:
        points.add(tuple(cfg["results_dismiss"]["coord"]))
    return points


@dataclass
class LiveResult:
    steps: int = 0
    taps: int = 0
    parked: bool = False
    park_step: int = None
    park_frame: str = None
    park_frame_sha256: str = None
    park_reason: str = None
    completed: bool = False
    states: dict = field(default_factory=dict)

    def to_json(self):
        return {
            "steps": self.steps,
            "taps": self.taps,
            "parked": self.parked,
            "park_step": self.park_step,
            "park_frame": self.park_frame,
            "park_frame_sha256": self.park_frame_sha256,
            "park_reason": self.park_reason,
            "completed": self.completed,
            "states": dict(sorted(self.states.items())),
        }


def _elapsed_ms(seconds):
    """Whole milliseconds (rounded) for honest audit reporting."""
    return int(round(seconds * 1000.0))


class LiveSession:
    """Capture, detect, decide, tap, wait, audit - with hard stop rails."""

    def __init__(self, config, transport, detector, audit_log,
                 frames_out=None, max_steps=1, sleep=None,
                 marker_detector=None, clock=None):
        if max_steps is not None and max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        self.config = config
        self.transport = transport
        self.detector = detector
        self.audit = audit_log
        self.frames_out = Path(frames_out) if frames_out else None
        self.max_steps = max_steps
        self._sleep = sleep if sleep is not None else time.sleep
        # Monotonic clock for wall-time deadlines.  Injectable so the
        # offline tests can advance time deterministically with a fake
        # clock instead of actually waiting.
        self._clock = clock if clock is not None else time.monotonic
        # Absolute monotonic deadline of the last post-card wait; the
        # Attack dispatch re-checks it immediately before tapping.
        self._poll_deadline = None
        self.marker_detector = marker_detector
        self.waves = WaveTracker(config["wave"])
        self.allowed = allowed_tap_points(config)

    def run(self):
        result = LiveResult()
        self.transport.connect()
        if self.frames_out is not None:
            self.frames_out.mkdir(parents=True, exist_ok=True)
        seq = 0
        turn = 1
        self._dismissals = 0
        while self.max_steps is None or seq < self.max_steps:
            frame = self.transport.screencap()
            seq += 1
            state = self.detector.detect(
                frame.image,
                np_charge_threshold=self.config["np"]["charge_threshold"])
            result.states[state.state] = result.states.get(state.state, 0) + 1

            wave = None
            try:
                wave = self.waves.current(frame.source)
            except WaveError as exc:
                action = park_action(str(exc))
            else:
                action = decide(state, self.config, wave)

            attack_coord = tuple(self.config["cards"]["attack_coord"])
            if not action.park:
                rogue = [tap for tap in action.taps if tap not in self.allowed]
                if rogue:
                    action = park_action(
                        "refusing taps outside the configured card/attack "
                        "coordinates: %r" % (rogue,))
                elif (action.kind == "tap_sequence" and action.taps
                      and tuple(action.taps[-1]) != attack_coord):
                    action = park_action(
                        "refusing a tap sequence that does not end with the "
                        "configured Attack coordinate %r: last tap %r"
                        % (attack_coord, tuple(action.taps[-1])))

            # Card taps are paced by tap_delay_ms.  The final Attack tap is
            # never sent blind: after the last card tap the session waits
            # pre_attack_settle_ms once, then polls (screencap + detect every
            # render_wait_ms, bounded by post_card_timeout_ms) until the
            # screen is strictly ATTACK_READY, and only then taps Attack.
            # If Attack is never confirmed the step parks with the cards
            # already sent, recorded honestly in the audit action.
            poll_info = None
            taps = list(action.taps)
            # Pre-tap marker evidence: the freshness baseline for the
            # optional post-pick confirmation below.  It comes only from the
            # injected marker detector (marker_detect contract); no real
            # recognizer exists, and anything untrustworthy is None.
            marker_baseline = None
            if self.config["marker_confirm"]["enabled"]:
                marker_baseline = self._marker_guard_picks(frame)
            if action.kind == "dismiss":
                # One configured, allowlisted dismissal tap per detected
                # results display, hard-capped per run; never an attack.
                limit = self.config["results_dismiss"]["max_taps"]
                if self._dismissals >= limit:
                    action = park_action(
                        "results display: dismissal tap limit reached (%d)"
                        % limit)
                else:
                    for x, y in taps:
                        self.transport.tap(x, y)
                    self._dismissals += 1
            elif len(taps) >= 2:
                attempted = []
                try:
                    for index, (x, y) in enumerate(taps[:-1]):
                        attempted.append((x, y))
                        self.transport.tap(x, y)
                        if index < len(taps) - 2 and self.config["tap_delay_ms"]:
                            self._sleep(self.config["tap_delay_ms"] / 1000.0)
                    ready, poll_info = self._await_attack_ready(marker_baseline)
                    # Final gate immediately before dispatching the Attack
                    # bridge: the poll returns ready only while in budget, but
                    # the deadline can expire in between, and no Attack may be
                    # sent once it has.
                    if ready and self._deadline_expired():
                        ready = False
                        poll_info["expired"] = True
                        poll_info["expired_before_attack"] = True
                    if ready:
                        attempted.append(tuple(taps[-1]))
                        self.transport.tap(*taps[-1])
                except FramesExhausted:
                    # Broken replay input, not a device condition: keep it
                    # visible as a failure instead of parking it.
                    raise
                except TransportError as exc:
                    # adb failed or timed out mid-sequence: never continue to
                    # (another) Attack.  Park with what was attempted; a
                    # timed-out tap has an unknown outcome, which the reason
                    # states.
                    action = Action(
                        "tap_sequence", attempted,
                        "transport failure after %d attempted tap(s): %s"
                        % (len(attempted), exc), park=True)
                else:
                    if not ready:
                        reason = (
                            "post-card wait: Attack not confirmed within %d ms "
                            "(polls %d, last state %r)"
                            % (self.config["post_card_timeout_ms"],
                               poll_info["polls"], poll_info["last_state"]))
                        if poll_info.get("expired_before_attack"):
                            reason += ", deadline expired before Attack dispatch"
                        if poll_info.get("transport_error"):
                            reason += (", transport error: %s"
                                       % poll_info["transport_error"])
                        if poll_info.get("marker_required"):
                            reason += (", marker verdict %r, verified %r"
                                       % (poll_info["marker_verdict"],
                                          poll_info["marker_verified"]))
                        action = Action(
                            "tap_sequence", taps[:-1], reason, park=True)
            else:
                # Degenerate single-tap sequence (no policy produces one):
                # send it as-is with no settle, as before.
                for x, y in taps:
                    self.transport.tap(x, y)

            extra = {
                "device": getattr(self.transport, "serial", None),
                "render_wait_ms": self.config["render_wait_ms"],
                "tap_delay_ms": self.config["tap_delay_ms"],
                "pre_attack_settle_ms": self.config["pre_attack_settle_ms"],
                "post_card_timeout_ms": self.config["post_card_timeout_ms"],
            }
            if poll_info is not None:
                extra["post_card_wait"] = poll_info
            self.audit.write(decision_record(
                seq=seq, mode=self.config["mode"],
                dry_run=self.transport.is_dry_run,
                frame=frame, state=state, action=action, wave=wave,
                turn=turn,
                extra=extra))

            if self.frames_out is not None:
                self._save_frame(frame, seq)

            result.steps = seq
            result.taps += len(action.taps)
            if action.park:
                result.parked = True
                result.park_step = seq
                result.park_frame = frame.source
                result.park_frame_sha256 = frame.sha256
                result.park_reason = action.reason
                break
            if action.kind == "dismiss":
                # A dismissal is not an attack: no turn/wave bookkeeping,
                # just let the screen render and look again.
                if self.config["render_wait_ms"]:
                    self._sleep(self.config["render_wait_ms"] / 1000.0)
                continue
            if action.taps:
                self.waves.note_attack()
                turn += 1
                if self.config["render_wait_ms"]:
                    self._sleep(self.config["render_wait_ms"] / 1000.0)
            else:
                result.completed = True
                break
        return result

    def _marker_guard_picks(self, frame):
        """Detector evidence for one frame, or None when it cannot be trusted.

        Calls the injected ``marker_detector`` (marker_detect contract) and
        forwards its output through ``marker_detect.guard_picks``: a plain
        slot -> badges mapping only when the observation is readable,
        unambiguous and carries THIS frame's identity.  No detector, a
        malformed observation or an exception all yield None, which the
        guard treats as unreadable - never as a pick.
        """
        if self.marker_detector is None:
            return None
        try:
            observation = self.marker_detector.detect(frame)
        except Exception:
            return None
        return marker_detect.guard_picks(observation, frame)

    def _deadline_expired(self):
        """True once the post-card budget of the last wait is spent."""
        return (self._poll_deadline is not None
                and self._clock() >= self._poll_deadline)

    def _await_attack_ready(self, marker_baseline=None):
        """Bounded state-polling wait after the final card tap.

        Waits ``pre_attack_settle_ms`` once, then polls (screencap + detect)
        every ``render_wait_ms`` until the screen is strictly
        ``ATTACK_READY`` or the ``post_card_timeout_ms`` deadline expires.
        The deadline is measured on the monotonic clock, so the settle
        sleep, the screencap/detect processing time and the marker checks
        all count against it (a sleep-counting version could wait far
        longer than configured).  Sleeps are clipped to the remaining
        budget and the deadline is enforced at three points: before every
        poll (the first one included - a settle may consume the whole
        budget), after detection and marker checks (a poll that finishes
        at or past the deadline is rejected even if it says
        ATTACK_READY), and again by the caller immediately before the
        Attack bridge tap.  An already-started transport call cannot be
        preempted, so the last poll may overrun; its result is then
        rejected.  Never taps: the caller sends the Attack bridge tap only
        on True.  A zero poll interval degenerates to a single poll.

        When ``marker_confirm.enabled`` is set, Attack additionally requires
        a verified fresh 1st/2nd/3rd badge match somewhere in this poll
        window.  ``marker_baseline`` is the pre-tap observation used to
        reject stale badges; None or unreadable means UNKNOWN and can never
        authorize Attack.  A positive contradiction - or an UNKNOWN screen -
        revokes a latched match and fresh evidence is required again;
        absence of evidence does not revoke.
        """
        poll_ms = self.config["render_wait_ms"]
        timeout_ms = self.config["post_card_timeout_ms"]
        gate = bool(self.config["marker_confirm"]["enabled"])
        order = list(self.config["cards"]["order"])
        info = {
            "polls": 0,
            "elapsed_ms": 0,
            "last_state": None,
            "marker_required": gate,
            "marker_verified": False,
            "marker_verdict": None,
            "marker_verdicts": [],
            "marker_rejections": [],
        }
        verified = False
        start = self._clock()
        deadline = start + timeout_ms / 1000.0
        self._poll_deadline = deadline
        initial_ms = self.config["pre_attack_settle_ms"]
        if initial_ms:
            remaining = deadline - self._clock()
            settle = max(0.0, min(initial_ms / 1000.0, remaining))
            if settle:
                self._sleep(settle)
        while True:
            now = self._clock()
            if now >= deadline:
                # No poll may start on an expired budget - not even the
                # first one (the settle can consume it entirely).
                info["expired"] = True
                info["elapsed_ms"] = _elapsed_ms(now - start)
                return False, info
            try:
                frame = self.transport.screencap()
            except FramesExhausted:
                # An exhausted replay means a broken recording or fixture,
                # not a device condition: never park it as a transport
                # failure - the replay must fail loudly.
                raise
            except TransportError as exc:
                # A failed or timed-out capture cannot be evaluated: no
                # Attack on it.  The caller records the reason and parks.
                info["transport_error"] = str(exc)
                info["elapsed_ms"] = _elapsed_ms(self._clock() - start)
                return False, info
            state = self.detector.detect(
                frame.image,
                np_charge_threshold=self.config["np"]["charge_threshold"])
            info["polls"] += 1
            info["last_state"] = state.state
            if gate:
                observed = self._marker_guard_picks(frame)
                if state.state == STATE_UNKNOWN:
                    # An UNKNOWN screen is positive evidence that a latched
                    # confirmation no longer applies: revoke it and require
                    # fresh badge evidence before Attack.  The frame's own
                    # markers are not trusted on an unrecognised screen.
                    verdict = "unknown-screen"
                    verified = False
                    info["marker_rejections"].append(verdict)
                else:
                    verdict = marker_confirm.classify_picks(
                        order, observed, baseline=marker_baseline)
                    if verdict == marker_confirm.COMPLETE:
                        verified = True
                    elif verdict in marker_confirm.REJECTED:
                        verified = False
                        info["marker_rejections"].append(verdict)
                info["marker_verdict"] = verdict
                info["marker_verdicts"].append(verdict)
                info["marker_verified"] = verified
            # Re-read the clock after detection AND marker checks: their
            # processing time counts against the same deadline, and a poll
            # that finishes at or past it is rejected even when ready.
            now = self._clock()
            info["elapsed_ms"] = _elapsed_ms(now - start)
            if now >= deadline:
                info["expired"] = True
                return False, info
            if state.state == STATE_ATTACK_READY and (not gate or verified):
                return True, info
            if poll_ms <= 0:
                return False, info
            self._sleep(min(poll_ms / 1000.0, deadline - now))

    def _save_frame(self, frame, seq):
        name = "%04d_%s.png" % (seq, frame.sha256[:12])
        path = self.frames_out / name
        if frame.raw is not None:
            data = frame.raw
        else:
            import cv2
            ok, encoded = cv2.imencode(".png", frame.image)
            if not ok:
                raise RuntimeError("cannot encode frame %d for saving" % seq)
            data = encoded.tobytes()
        with open(path, "wb") as handle:
            handle.write(data)
        return path
