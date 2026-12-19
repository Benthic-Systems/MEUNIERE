"""Offline acceptance tests for missing third-card-badge handling.

Two layers are exercised separately and must not be conflated:

* marker helper only (``zerosail_driver.marker_confirm``): a pure
  function over synthetic marker observations. No image, no policy.
* policy/driver level: ``policy.decide`` is now marker-free (confirmation
  moved to the post-card poll in ``live.LiveSession``, see
  ``tests/test_post_card_marker_guard.py``); ``Driver.run`` keeps the
  turn-counts-only-after-Attack rule.

Acceptance rule under test (MASTER, 2026-12-18): 1st and 2nd without
3rd must never emit Attack, repeat a tap, or advance the turn, even if
the separate pre-tap colour-readiness check passed.

NO validated visual source supplies marker observations (detection.py
has no marker recognition), so observations here are injected fixtures
only; the gate fails closed whenever they are absent or ambiguous.

Known real negative example (visually verified 2026-12-18, read in
memory, never copied):
  E:/digitalis/part2/evidence/zerosail-rate-isolation/
  meuniere-turn-retest-20261216T125131Z/driver-frames-turn/
  0002_7005912dbf50.png
  observed badges: slot 0 = 1st, slot 1 = 2nd, slots 2-4 = none.
"""

import json
import os
import tempfile
import unittest

import cv2
import numpy as np

from zerosail_driver import config as config_module
from zerosail_driver import policy
from zerosail_driver.audit import AuditLog
from zerosail_driver.detection import (
    STATE_CARD_SELECTION, STATE_UNKNOWN, CardDetection, FrameState, Match)
from zerosail_driver.driver import Driver
from zerosail_driver.marker_confirm import classify_picks, confirm_picks
from zerosail_driver.transport import DryRunTransport

ORDER = [0, 1, 2]

# Visually observed on 0002_7005912dbf50.png: 1st on slot 0, 2nd on slot 1.
KNOWN_REAL_TWO_BADGE = {0: {1}, 1: {2}}


def _card(slot):
    return CardDetection(
        slot=slot, color="Arts",
        color_scores={"Arts": Match(0.0, 0, 0)},
        color_match=Match(0.0, 0, 0),
        weak=Match(1.0, 0, 0), resist=Match(1.0, 0, 0), overlay=None)


def _card_state(marker_picks=None):
    """A frame whose pre-tap colour readiness check passed (5/5)."""
    return FrameState(
        state=STATE_CARD_SELECTION,
        detail="attack=0.287973 present=false colors=5/5",
        attack=Match(0.287973, 0, 0), attack_present=False,
        cards=[_card(slot) for slot in range(5)],
        np_gauge_means=[46.8, 47.4, 54.5],
        np_available=[False, False, False],
        marker_picks=marker_picks)


def _unknown_state():
    return FrameState(STATE_UNKNOWN, "blank", Match(1.0, 0, 0), False,
                      [], [0.0, 0.0, 0.0], [False, False, False])


def _gated_config():
    cfg = config_module.default_config()
    cfg["marker_confirm"]["enabled"] = True
    return cfg


class _FakeDetector:
    """Returns a fixed state per frame index; no image analysis."""

    def __init__(self, states):
        self._states = list(states)

    def detect(self, image, np_charge_threshold=55.0):
        return self._states.pop(0)


class MarkerHelperSyntheticTests(unittest.TestCase):
    """Exercises ONLY the marker helper; nothing here touches policy."""

    def test_real_two_badge_frame_is_unverified(self):
        # 1st and 2nd observed, 3rd missing: never a complete set.  The
        # baseline is an explicitly known empty frame here; a None or
        # unreadable baseline is UNKNOWN and is covered in
        # tests/test_post_card_marker_guard.py.
        self.assertEqual(
            confirm_picks(ORDER, KNOWN_REAL_TWO_BADGE, baseline={}),
            "unverified")
        self.assertEqual(
            classify_picks(ORDER, KNOWN_REAL_TWO_BADGE, baseline={}),
            "missing")

    def test_right_order_is_complete(self):
        self.assertEqual(
            confirm_picks(ORDER, {0: {1}, 1: {2}, 2: {3}}, baseline={}),
            "complete")

    def test_stale_markers_are_unverified(self):
        # Markers left from a previous turn (3rd, 1st, 2nd).
        self.assertEqual(
            confirm_picks(ORDER, {0: {3}, 1: {1}, 2: {2}}, baseline={}),
            "unverified")
        self.assertEqual(
            classify_picks(ORDER, {0: {3}, 1: {1}, 2: {2}}, baseline={}),
            "wrong-slot")

    def test_duplicate_markers_are_unverified(self):
        self.assertEqual(
            confirm_picks(ORDER, {0: {1, 2}, 1: {2}, 2: {3}}, baseline={}),
            "unverified")
        self.assertEqual(
            classify_picks(ORDER, {0: {1, 2}, 1: {2}, 2: {3}}, baseline={}),
            "duplicate")

    def test_wrong_slot_markers_are_unverified(self):
        # 1st/2nd/3rd all present but on the wrong slots.
        self.assertEqual(
            confirm_picks(ORDER, {0: {2}, 1: {1}, 2: {3}}, baseline={}),
            "unverified")

    def test_unreadable_markers_are_unverified(self):
        self.assertEqual(classify_picks(ORDER, None), "unreadable")
        self.assertEqual(classify_picks(ORDER, "1st,2nd,3rd"), "unreadable")


class PolicyLevelTests(unittest.TestCase):
    """Exercises policy.decide with the marker gate enabled."""

    def test_complete_markers_permit_attack(self):
        action = policy.decide(
            _card_state({0: {1}, 1: {2}, 2: {3}}), _gated_config(), 1)
        self.assertEqual(action.kind, "tap_sequence")
        self.assertEqual(len(action.taps), 4)
        self.assertEqual(tuple(action.taps[-1]), (915, 590))

    def test_pre_tap_markers_no_longer_gate(self):
        # The marker confirmation MOVED to the post-card poll in
        # live.LiveSession (2026-12-18): policy.decide only performs the
        # 5/5 colour readiness check.  Injected pre-tap markers therefore
        # no longer park here; the post-tap guard is covered by
        # tests/test_post_card_marker_guard.py.
        for markers in (KNOWN_REAL_TWO_BADGE,       # missing 3rd
                        {0: {3}, 1: {1}, 2: {2}},   # stale
                        {0: {1, 2}, 1: {2}, 2: {3}},  # duplicate
                        {0: {2}, 1: {1}, 2: {3}},   # wrong slot
                        None):                     # no observation
            action = policy.decide(_card_state(markers), _gated_config(), 1)
            self.assertEqual(action.kind, "tap_sequence", markers)
            self.assertEqual(len(action.taps), 4, markers)

    def test_gate_disabled_keeps_prior_behaviour(self):
        # The live entry point is untouched: with the gate off, a 5/5
        # frame taps exactly as before, even with no marker source.
        action = policy.decide(_card_state(None),
                               config_module.default_config(), 1)
        self.assertEqual(action.kind, "tap_sequence")
        self.assertEqual(len(action.taps), 4)


class DryRunDriverTests(unittest.TestCase):
    """Exercises Driver.run over recorded taps and turn bookkeeping."""

    def _run(self, markers):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))
        first = os.path.join(tmp, "first.png")
        second = os.path.join(tmp, "second.png")
        for path in (first, second):
            cv2.imwrite(path, np.zeros((768, 1024, 3), np.uint8))
        audit_path = os.path.join(tmp, "audit.jsonl")
        transport = DryRunTransport([first, second])
        detector = _FakeDetector([_card_state(markers), _unknown_state()])
        with AuditLog(audit_path, dry_run=True) as audit_log:
            driver = Driver(_gated_config(), transport, detector, audit_log)
            result = driver.run()
        with open(audit_path, "r", encoding="ascii") as handle:
            records = [json.loads(line) for line in handle]
        return transport, result, records

    def test_positive_dry_run_taps_and_counts_turn_after_attack(self):
        transport, result, records = self._run({0: {1}, 1: {2}, 2: {3}})
        self.assertEqual(transport.recorded_taps,
                         [(130, 520), (320, 520), (510, 520), (915, 590)])
        self.assertTrue(result.parked)
        # The park is on the second frame, after the turn was counted.
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["action"]["type"], "tap_sequence")
        self.assertEqual(records[1]["turn"], 2)

    def test_malformed_markers_do_not_crash_dry_run_audit(self):
        # Malformed marker values used to raise in scores_json() while the
        # audit record was written.  They must serialize and leave the
        # ordinary dry-run bookkeeping intact.
        for markers in ({0: None}, {0: 1}, {0: {True}}, {0: "1st"}):
            transport, result, records = self._run(markers)
            self.assertEqual(len(records), 2, markers)
            self.assertEqual(transport.recorded_taps,
                             [(130, 520), (320, 520), (510, 520),
                              (915, 590)], markers)
            self.assertEqual(records[1]["turn"], 2, markers)


if __name__ == "__main__":
    unittest.main()
