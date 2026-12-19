"""LiveSession-level regression tests for the post-card marker guard.

2026-12-18 fix of the offline review findings: the 1st/2nd/3rd badge
confirmation now runs in the post-card poll (after the card taps, before
the Attack bridge), freshness is judged against the pre-tap frame, and
malformed marker values park instead of crashing the audit writer.

SYNTHETIC EVIDENCE ONLY
-----------------------
``detection.py`` has no marker recognition, so every marker observation
here is an explicitly injected fixture.  The only real saved frame with
badges is the known negative example (visually verified earlier, read in
memory, never copied):

  E:/digitalis/part2/evidence/zerosail-rate-isolation/
  meuniere-turn-retest-20261216T125131Z/driver-frames-turn/
  0002_7005912dbf50.png
  observed badges: slot 0 = 1st, slot 1 = 2nd, slots 2-4 = none.

No saved image carries a 3rd badge, so the positive case is synthetic and
remains a visual-validation blocker.  The guard stays disabled by
default; these tests enable it explicitly.

No VM, ADB, game, screenshots, installs, network, pushes or merges.
"""

import hashlib
import json
import os
import shutil
import tempfile
import unittest

import numpy as np

from zerosail_driver import config as config_module
from zerosail_driver.audit import AuditLog
from zerosail_driver.detection import (
    STATE_ATTACK_READY, STATE_CARD_SELECTION, STATE_UNKNOWN,
    CardDetection, FrameState, Match)
from zerosail_driver.live import LiveSession
from zerosail_driver.marker_confirm import classify_picks
from zerosail_driver.marker_detect import MarkerObservation
from zerosail_driver.transport import Frame

ORDER = [0, 1, 2]
CARD_SLOTS = [(130, 520), (320, 520), (510, 520)]
ATTACK = (915, 590)

# Synthetic: no saved frame shows a third badge yet.
FRESH_THREE = {0: {1}, 1: {2}, 2: {3}}
# Real negative example (see module docstring): 1st + 2nd only.
KNOWN_REAL_TWO_BADGE = {0: {1}, 1: {2}}


def _card(slot):
    return CardDetection(
        slot=slot, color="Arts",
        color_scores={"Arts": Match(0.0, 0, 0)},
        color_match=Match(0.0, 0, 0),
        weak=Match(1.0, 0, 0), resist=Match(1.0, 0, 0), overlay=None)


def _card_state(markers=None):
    """Card-selection frame whose 5/5 colour readiness passed."""
    return FrameState(
        state=STATE_CARD_SELECTION,
        detail="attack=0.287973 present=false colors=5/5",
        attack=Match(0.287973, 0, 0), attack_present=False,
        cards=[_card(slot) for slot in range(5)],
        np_gauge_means=[46.8, 47.4, 54.5],
        np_available=[False, False, False],
        marker_picks=markers)


def _attack_ready_state(markers=None):
    return FrameState(
        state=STATE_ATTACK_READY,
        detail="attack=0.000000 present=true colors=0/5",
        attack=Match(0.0, 0, 0), attack_present=True, cards=[],
        np_gauge_means=[0.0, 0.0, 0.0],
        np_available=[False, False, False],
        marker_picks=markers)


def _unknown_state():
    return FrameState(STATE_UNKNOWN, "blank", Match(1.0, 0, 0), False,
                      [], [0.0, 0.0, 0.0], [False, False, False])


def _frame(name):
    identity = hashlib.sha256(name.encode("ascii")).hexdigest()
    return Frame(np.zeros((768, 1024, 3), np.uint8), name, identity)


def _gated_config(timeout_ms=100):
    cfg = config_module.default_config()
    cfg["marker_confirm"]["enabled"] = True
    cfg["render_wait_ms"] = 50
    cfg["tap_delay_ms"] = 0
    cfg["pre_attack_settle_ms"] = 0
    cfg["post_card_timeout_ms"] = timeout_ms
    return cfg


class _VirtualClock:
    """Deterministic monotonic clock: only sleeps advance time."""

    def __init__(self, start=0.0):
        self.now = float(start)

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        if seconds < 0:
            raise AssertionError("negative sleep %r" % (seconds,))
        self.now += seconds


class FakeTransport:
    """Recorded-frame replay: records taps, spawns nothing."""

    is_dry_run = True
    serial = "fake-127.0.0.1:5556"

    def __init__(self, frames):
        self._frames = list(frames)
        self._taps = []
        self.connected = False

    def connect(self):
        self.connected = True

    def screencap(self):
        if not self._frames:
            raise AssertionError("fake transport ran out of frames")
        if len(self._frames) > 1:
            return self._frames.pop(0)
        return self._frames[0]

    def tap(self, x, y):
        self._taps.append((int(x), int(y)))

    def pull(self, remote, local, expected_sha256=None):
        raise AssertionError("pull is not used in a replay")

    @property
    def recorded_taps(self):
        return list(self._taps)


class ScriptedDetector:
    """Returns scripted states in order; the last one repeats."""

    def __init__(self, states):
        self._states = list(states)

    def detect(self, image, np_charge_threshold=55.0):
        if not self._states:
            raise AssertionError("scripted detector ran out of states")
        if len(self._states) > 1:
            return self._states.pop(0)
        return self._states[0]


class ScriptedMarkerDetector:
    """SYNTHETIC fixture detector: performs NO image recognition.

    Yields pre-injected observations in frame order (repeating the last
    one) and stamps each with the identity of the frame it was asked
    about.  None means unreadable; a dict is a readable pick map.  This
    lets the tests exercise the marker_detect contract end to end without
    pretending that badges were recognized.
    """

    def __init__(self, observations):
        self._observations = list(observations)

    def detect(self, frame):
        if not self._observations:
            return MarkerObservation.unreadable(frame, "fixture: exhausted")
        value = (self._observations.pop(0)
                 if len(self._observations) > 1 else self._observations[0])
        if value is None:
            return MarkerObservation.unreadable(frame, "fixture: no evidence")
        if isinstance(value, MarkerObservation):
            return value
        return MarkerObservation.seen(frame, value)


class _ReplayCase(unittest.TestCase):

    def _run(self, frames, states, cfg, max_steps):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        audit_path = os.path.join(tmp, "audit.jsonl")
        transport = FakeTransport([_frame(name) for name in frames])
        detector = ScriptedDetector(states)
        # The states' injected marker_picks are handed to the marker
        # detector fixture; the guard itself only ever sees detector output.
        marks = [getattr(state, "marker_picks", None) for state in states]
        marker_detector = ScriptedMarkerDetector(marks)
        clock = _VirtualClock()
        with AuditLog(audit_path, dry_run=True) as audit_log:
            session = LiveSession(cfg, transport, detector, audit_log,
                                  max_steps=max_steps,
                                  sleep=clock.sleep, clock=clock.monotonic,
                                  marker_detector=marker_detector)
            result = session.run()
        with open(audit_path, "r", encoding="ascii") as handle:
            records = [json.loads(line) for line in handle]
        return transport, result, records


class MarkerHelperValidationTests(unittest.TestCase):
    """Duplicate orders, booleans and invalid marker types are rejected."""

    def test_duplicate_order_rejected(self):
        for order in ([0, 0, 1], [0, 1, 1], [2, 2, 2], [0, 1]):
            with self.subTest(order=order):
                self.assertEqual(
                    classify_picks(order, FRESH_THREE), "invalid-order")

    def test_invalid_order_types_rejected(self):
        for order in (None, "012", [True, 1, 2], [0, "1", 2],
                      [0, -1, 2], [], [0, 1, 2.0]):
            with self.subTest(order=order):
                self.assertEqual(
                    classify_picks(order, FRESH_THREE), "invalid-order")

    def test_boolean_markers_rejected(self):
        for observed in ({0: {True}, 1: {2}, 2: {3}},
                         {0: {1}, 1: {False}, 2: {3}},
                         {True: {1}, 1: {2}, 2: {3}}):
            with self.subTest(observed=observed):
                self.assertEqual(
                    classify_picks(ORDER, observed), "unreadable")
        # A bool order element is also rejected (bool is an int subclass).
        self.assertEqual(
            classify_picks([False, 1, 2], FRESH_THREE), "invalid-order")

    def test_invalid_marker_types_rejected(self):
        for observed in ({0: 1}, {0: "1"}, {0: None}, {0: {1.5}},
                         {0: {None}}, {0: {"1"}}, {0: [True]},
                         {0: {1}, 1: {2}, 2: object()}, "1st,2nd,3rd",
                         {0: {1}, 1: {2}, "2": {3}}):
            with self.subTest(observed=observed):
                self.assertEqual(
                    classify_picks(ORDER, observed), "unreadable")

    def test_fresh_complete_and_stale_baseline(self):
        # No baseline at all is UNKNOWN: one frame alone proves nothing
        # about freshness, so it must never authorize.
        self.assertEqual(classify_picks(ORDER, FRESH_THREE),
                         "unknown-baseline")
        self.assertEqual(
            classify_picks(ORDER, FRESH_THREE, baseline=None),
            "unknown-baseline")
        # An explicitly known EMPTY baseline is the valid transition case.
        self.assertEqual(
            classify_picks(ORDER, FRESH_THREE, baseline={}), "complete")
        self.assertEqual(
            classify_picks(ORDER, FRESH_THREE, baseline=FRESH_THREE),
            "stale")
        # Reusing one pre-tap marker is ambiguous, not fresh.
        self.assertEqual(
            classify_picks(ORDER, FRESH_THREE, baseline={0: {1}}),
            "ambiguous")
        # A malformed baseline is UNKNOWN, never ignored.
        self.assertEqual(
            classify_picks(ORDER, FRESH_THREE, baseline={0: None}),
            "unknown-baseline")


class PostCardGuardReplayTests(_ReplayCase):
    """End-to-end via LiveSession + fake transport, gate enabled."""

    def test_fresh_transition_permits_attack_and_counts_turn(self):
        # pre-tap: a KNOWN empty baseline (no badges); post-tap: 1st/2nd/3rd
        # appear; then the Attack button is ready (badge frame may no
        # longer show badges).
        transport, result, records = self._run(
            ["card.png", "three-badge.png", "attack-ready.png",
             "unknown.png"],
            [_card_state({}), _card_state(FRESH_THREE),
             _attack_ready_state(None), _unknown_state()],
            _gated_config(), max_steps=2)
        self.assertEqual(transport.recorded_taps,
                         CARD_SLOTS + [ATTACK])
        self.assertEqual(records[0]["action"]["type"], "tap_sequence")
        self.assertTrue(records[0]["post_card_wait"]["marker_verified"])
        self.assertEqual(records[1]["turn"], 2)
        self.assertTrue(result.parked)

    def test_identical_stale_markers_park_without_attack(self):
        # Pre-tap frame already shows a complete set (left over from an
        # earlier turn); the poll sees exactly the same set again.
        transport, result, records = self._run(
            ["card.png", "stale.png"],
            [_card_state(FRESH_THREE), _card_state(FRESH_THREE)],
            _gated_config(), max_steps=1)
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)
        self.assertEqual(records[0]["turn"], 1)
        self.assertEqual(records[0]["action"]["type"], "tap_sequence")
        self.assertTrue(records[0]["action"]["park"])
        self.assertIn("stale",
                      records[0]["post_card_wait"]["marker_rejections"])

    def test_partial_two_badges_park_without_attack(self):
        transport, result, records = self._run(
            ["card.png", "two-badge.png", "attack-ready.png"],
            [_card_state({}), _card_state(KNOWN_REAL_TWO_BADGE),
             _attack_ready_state(None)],
            _gated_config(), max_steps=1)
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)
        self.assertEqual(records[0]["turn"], 1)
        wait = records[0]["post_card_wait"]
        self.assertIn("missing", wait["marker_verdicts"])
        self.assertFalse(wait["marker_verified"])

    def test_attack_ready_without_marker_evidence_parks(self):
        transport, result, records = self._run(
            ["card.png", "attack-ready.png"],
            [_card_state({}), _attack_ready_state(None)],
            _gated_config(), max_steps=1)
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)
        self.assertFalse(records[0]["post_card_wait"]["marker_verified"])

    def test_unknown_baseline_never_authorizes_attack(self):
        # Gap 1: None or an unreadable pre-tap baseline is UNKNOWN.  Even a
        # complete-looking badge set afterwards must not authorize Attack:
        # freshness cannot be established without the pre-tap frame.
        for pre in (None, {0: None}, {0: 1}, {0: {True}}, "garbage"):
            with self.subTest(pre=pre):
                transport, result, records = self._run(
                    ["card.png", "three-badge.png", "attack-ready.png"],
                    [_card_state(pre), _card_state(FRESH_THREE),
                     _attack_ready_state(None)],
                    _gated_config(), max_steps=1)
                self.assertEqual(transport.recorded_taps, CARD_SLOTS)
                self.assertNotIn(ATTACK, transport.recorded_taps)
                self.assertTrue(result.parked)
                self.assertEqual(records[0]["turn"], 1)
                wait = records[0]["post_card_wait"]
                self.assertFalse(wait["marker_verified"])
                self.assertIn("unknown-baseline", wait["marker_verdicts"])

    def test_unknown_screen_revokes_latched_confirmation(self):
        # Gap 2: a fresh complete set latches, then an UNKNOWN screen
        # appears.  The latch is revoked; the later ATTACK_READY frame
        # alone must not authorize Attack.
        transport, result, records = self._run(
            ["card.png", "three-badge.png", "unknown.png",
             "attack-ready.png"],
            [_card_state({}), _card_state(FRESH_THREE), _unknown_state(),
             _attack_ready_state(None)],
            _gated_config(), max_steps=1)
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)
        self.assertEqual(records[0]["turn"], 1)
        wait = records[0]["post_card_wait"]
        self.assertIn("complete", wait["marker_verdicts"])
        self.assertIn("unknown-screen", wait["marker_rejections"])
        self.assertFalse(wait["marker_verified"])

    def test_fresh_evidence_after_unknown_permits_attack(self):
        # After the UNKNOWN revokes the latch, a NEW complete set re-latches
        # and only then may Attack be emitted.
        transport, result, records = self._run(
            ["card.png", "three-badge.png", "unknown.png",
             "three-badge-2.png", "attack-ready.png"],
            [_card_state({}), _card_state(FRESH_THREE), _unknown_state(),
             _card_state(FRESH_THREE), _attack_ready_state(None)],
            _gated_config(timeout_ms=200), max_steps=2)
        self.assertEqual(transport.recorded_taps, CARD_SLOTS + [ATTACK])
        self.assertEqual(records[0]["turn"], 1)
        wait = records[0]["post_card_wait"]
        self.assertTrue(wait["marker_verified"])
        self.assertEqual(wait["marker_verdicts"].count("complete"), 2)
        self.assertIn("unknown-screen", wait["marker_rejections"])
        self.assertEqual(records[1]["turn"], 2)

    def test_malformed_values_park_and_audit_does_not_crash(self):
        # Malformed values on the pre-tap frame exercise scores_json();
        # malformed values during the poll exercise classify_picks().
        for pre, post in (({0: None}, FRESH_THREE),
                          ({0: 1}, FRESH_THREE),
                          ({0: {True}}, FRESH_THREE),
                          ({0: "1st"}, FRESH_THREE),
                          (None, {0: None}),
                          (None, {0: 1}),
                          (None, {0: {True}}),
                          (None, {0: {1.5}}),
                          ("garbage", FRESH_THREE)):
            with self.subTest(pre=pre, post=post):
                transport, result, records = self._run(
                    ["card.png", "poll.png"],
                    [_card_state(pre), _card_state(post)],
                    _gated_config(), max_steps=1)
                self.assertEqual(len(records), 1)
                self.assertEqual(transport.recorded_taps, CARD_SLOTS)
                self.assertNotIn(ATTACK, transport.recorded_taps)
                self.assertTrue(result.parked)
                self.assertEqual(records[0]["turn"], 1)

    def test_timeout_sends_cards_once_and_never_repeats(self):
        # The poll never reaches a complete, fresh set: park after the
        # timeout with each card tapped exactly once, no Attack, and no
        # turn advance.
        transport, result, records = self._run(
            ["card.png", "unknown.png"],
            [_card_state({}), _unknown_state()],
            _gated_config(), max_steps=1)
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertEqual(len(transport.recorded_taps),
                         len(set(transport.recorded_taps)))
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)
        wait = records[0]["post_card_wait"]
        self.assertGreaterEqual(wait["polls"], 1)
        self.assertFalse(wait["marker_verified"])
        # The parked step is still turn 1: no Attack tap means no turn.
        self.assertEqual(records[0]["turn"], 1)
        self.assertTrue(records[0]["action"]["park"])
        self.assertEqual(records[0]["action"]["taps"],
                         [list(tap) for tap in CARD_SLOTS])

    def test_default_gate_off_keeps_legacy_behaviour(self):
        transport, result, records = self._run(
            ["card.png", "attack-ready.png", "unknown.png"],
            [_card_state(None), _attack_ready_state(None),
             _unknown_state()],
            config_module.default_config(), max_steps=2)
        self.assertEqual(transport.recorded_taps, CARD_SLOTS + [ATTACK])
        self.assertFalse(
            records[0]["post_card_wait"]["marker_required"])
        self.assertEqual(records[1]["turn"], 2)
        self.assertTrue(result.parked)


if __name__ == "__main__":
    unittest.main()
