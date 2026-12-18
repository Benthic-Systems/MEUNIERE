"""Marker detector contract tests: offline, synthetic where labelled.

REAL NEGATIVE CASES (read-only) use the two saved frames from
``meuniere-turn-retest-20261216T125131Z/driver-frames-turn/``:

* ``0001_ef025b383f81.png`` - the 5/5 control frame with NO badges;
* ``0002_7005912dbf50.png`` - the known two-badge frame
  (1st on slot 0, 2nd on slot 1, slots 2-4 empty).

NO real three-badge frame exists.  The positive path is SYNTHETIC: a
generated blank image plus an INJECTED observation keyed to its frame
identity.  The fixture detectors perform NO image recognition, so nothing
here demonstrates that badges can be recognized - it only pins the
contract and the guard plumbing.

End-to-end cases run through the actual dry-run entry point:
``transport.DryRunTransport`` + ``LiveSession.run`` with an injected
``marker_detect.MarkerDetector``.

No VM, ADB, game, new screenshots, installs, network or repo writes.
"""

import hashlib
import json
import os
import shutil
import tempfile
import unittest

import cv2
import numpy as np

from zerosail_driver import config as config_module
from zerosail_driver.audit import AuditLog
from zerosail_driver.detection import (
    STATE_ATTACK_READY, STATE_CARD_SELECTION, STATE_UNKNOWN,
    CardDetection, FrameState, Match)
from zerosail_driver.live import LiveSession
from zerosail_driver.marker_confirm import classify_picks
from zerosail_driver.marker_detect import (
    MarkerDetector, MarkerObservation, NullMarkerDetector, guard_picks)
from zerosail_driver.transport import DryRunTransport, Frame

EVIDENCE_DIR = (r"E:\digitalis\part2\evidence\zerosail-rate-isolation"
                r"\meuniere-turn-retest-20261216T125131Z\driver-frames-turn")
NO_BADGE_PATH = os.path.join(EVIDENCE_DIR, "0001_ef025b383f81.png")
TWO_BADGE_PATH = os.path.join(EVIDENCE_DIR, "0002_7005912dbf50.png")
NO_BADGE_SHA = ("ef025b383f8112384fefefc8644ff44f99798e0d2cc50476bad6d17e657f9b44")
TWO_BADGE_SHA = ("7005912dbf50fb50c8a157b1666fb0103bba079ad0a1889d5f269cb7957060bc")
SAVED_FRAMES_PRESENT = (os.path.isfile(NO_BADGE_PATH)
                       and os.path.isfile(TWO_BADGE_PATH))

CARD_SLOTS = [(130, 520), (320, 520), (510, 520)]
ATTACK = (915, 590)

# SYNTHETIC: injected, never recognized.  No saved frame shows a 3rd badge.
SYNTH_THREE = {0: {1}, 1: {2}, 2: {3}}


def _card(slot):
    return CardDetection(
        slot=slot, color="Arts",
        color_scores={"Arts": Match(0.0, 0, 0)},
        color_match=Match(0.0, 0, 0),
        weak=Match(1.0, 0, 0), resist=Match(1.0, 0, 0), overlay=None)


def _card_state():
    """A card-selection frame whose 5/5 colour readiness passed."""
    return FrameState(
        state=STATE_CARD_SELECTION,
        detail="attack=0.287973 present=false colors=5/5",
        attack=Match(0.287973, 0, 0), attack_present=False,
        cards=[_card(slot) for slot in range(5)],
        np_gauge_means=[46.8, 47.4, 54.5],
        np_available=[False, False, False])


def _attack_ready_state():
    return FrameState(
        state=STATE_ATTACK_READY,
        detail="attack=0.000000 present=true colors=0/5",
        attack=Match(0.0, 0, 0), attack_present=True, cards=[],
        np_gauge_means=[0.0, 0.0, 0.0],
        np_available=[False, False, False])


class ScriptedStateDetector:
    """Returns scripted UI states in order; the last one repeats."""

    def __init__(self, states):
        self._states = list(states)

    def detect(self, image, np_charge_threshold=55.0):
        if not self._states:
            raise AssertionError("scripted state detector ran out of states")
        if len(self._states) > 1:
            return self._states.pop(0)
        return self._states[0]


class LookupMarkerDetector(MarkerDetector):
    """SYNTHETIC fixture: injected observations by frame SHA-256.

    Performs NO image recognition.  Frames not in the table are unreadable.
    """

    def __init__(self, table):
        self._table = dict(table)

    def detect(self, frame):
        value = self._table.get(frame.sha256)
        if value is None:
            return MarkerObservation.unreadable(
                frame, "fixture: no observation for this frame")
        return MarkerObservation.seen(frame, value)


class AmbiguousMarkerDetector(MarkerDetector):
    """SYNTHETIC fixture: complete-looking but ambiguous evidence."""

    def detect(self, frame):
        return MarkerObservation.seen(
            frame, SYNTH_THREE, ambiguous=True,
            detail="fixture: conflicting badge evidence")


class WrongIdentityMarkerDetector(MarkerDetector):
    """SYNTHETIC fixture: evidence stamped with a different frame."""

    def detect(self, frame):
        return MarkerObservation(
            "other-frame.png", "b" * 64, picks=SYNTH_THREE)


class RaisingMarkerDetector(MarkerDetector):
    """Fixture that violates the contract by raising."""

    def detect(self, frame):
        raise RuntimeError("fixture detector failure")


def _saved_frame(path):
    transport = DryRunTransport([path])
    return transport.screencap()


def _gated_config(timeout_ms=0):
    cfg = config_module.default_config()
    cfg["marker_confirm"]["enabled"] = True
    cfg["render_wait_ms"] = 0
    cfg["tap_delay_ms"] = 0
    cfg["pre_attack_settle_ms"] = 0
    cfg["post_card_timeout_ms"] = timeout_ms
    return cfg


class _DryRunCase(unittest.TestCase):

    def _run(self, frame_paths, states, marker_detector, cfg, max_steps=1):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        audit_path = os.path.join(tmp, "audit.jsonl")
        transport = DryRunTransport(frame_paths)
        with AuditLog(audit_path, dry_run=True) as audit_log:
            session = LiveSession(
                cfg, transport, ScriptedStateDetector(states), audit_log,
                max_steps=max_steps, sleep=lambda seconds: None,
                marker_detector=marker_detector)
            result = session.run()
        with open(audit_path, "r", encoding="ascii") as handle:
            records = [json.loads(line) for line in handle]
        return transport, result, records


class ObservationContractTests(unittest.TestCase):
    """The input/output contract and the fail-closed bridge."""

    def _frame(self, name="synthetic.png"):
        identity = hashlib.sha256(name.encode("ascii")).hexdigest()
        return Frame(np.zeros((4, 4, 3), np.uint8), name, identity)

    def test_matching_readable_unambiguous_is_forwarded(self):
        frame = self._frame()
        observation = MarkerObservation.seen(frame, {0: {1}, 1: {2}})
        self.assertEqual(guard_picks(observation, frame),
                         {0: {1}, 1: {2}})

    def test_unreadable_is_never_forwarded(self):
        frame = self._frame()
        observation = MarkerObservation.unreadable(frame, "no recognition")
        self.assertFalse(observation.readable)
        self.assertIsNone(observation.picks)
        self.assertIsNone(guard_picks(observation, frame))

    def test_ambiguous_is_never_forwarded(self):
        frame = self._frame()
        observation = MarkerObservation.seen(
            frame, SYNTH_THREE, ambiguous=True)
        self.assertIsNone(guard_picks(observation, frame))

    def test_frame_identity_mismatch_is_never_forwarded(self):
        frame = self._frame()
        other = self._frame("other.png")
        observation = MarkerObservation.seen(other, SYNTH_THREE)
        self.assertIsNone(guard_picks(observation, frame))

    def test_missing_empty_or_malformed_identity_is_never_forwarded(self):
        # Equality alone is not enough: None == None, "" == "" and any
        # matching string would otherwise forward picks from a frame with
        # no usable identity.  The guard requires a 64-char lowercase hex
        # SHA-256 on both sides of the comparison.
        picks = {0: {1}, 1: {2}, 2: {3}}
        for identity in (None, "", "not-a-hash", "A" * 64, "a" * 63,
                         "a" * 65, "g" * 64, 123, b"a" * 64):
            with self.subTest(identity=identity):
                frame = Frame(np.zeros((4, 4, 3), np.uint8), "x.png",
                              identity)
                observation = MarkerObservation("x.png", identity,
                                                 picks=picks)
                self.assertIsNone(guard_picks(observation, frame))
        # A malformed identity is rejected even against a well-formed frame.
        frame = self._frame()
        for identity in (None, "", "not-a-hash"):
            with self.subTest(valid_frame=identity):
                observation = MarkerObservation("synthetic.png", identity,
                                                 picks=picks)
                self.assertIsNone(guard_picks(observation, frame))

    def test_invalid_evidence_is_never_forwarded(self):
        frame = self._frame()
        for picks in ({0: {0}}, {0: {4}}, {0: {True}}, {-1: {1}},
                      {0: 1}, {0: None}, {True: {1}}, "1st", None):
            with self.subTest(picks=picks):
                observation = MarkerObservation.seen(frame, picks)
                self.assertIsNone(guard_picks(observation, frame))

    def test_missing_or_foreign_observation_is_never_forwarded(self):
        frame = self._frame()
        self.assertIsNone(guard_picks(None, frame))
        self.assertIsNone(guard_picks(SYNTH_THREE, frame))
        self.assertIsNone(guard_picks(
            MarkerObservation.seen(frame, SYNTH_THREE), None))

    def test_null_detector_reports_unreadable(self):
        frame = self._frame()
        observation = NullMarkerDetector().detect(frame)
        self.assertFalse(observation.readable)
        self.assertFalse(observation.ambiguous)
        self.assertIsNone(guard_picks(observation, frame))

    def test_to_json_survives_malformed_picks(self):
        frame = self._frame()
        for picks in ({0: None}, {0: 1}, {0: {True}}, "1st", None):
            with self.subTest(picks=picks):
                observation = MarkerObservation.seen(frame, picks)
                self.assertIn("frame_sha256",
                              json.loads(json.dumps(observation.to_json())))


@unittest.skipUnless(SAVED_FRAMES_PRESENT, "saved frames not present")
class SavedFrameNegativeTests(unittest.TestCase):
    """The two real frames are negative cases for badge recognition."""

    def test_saved_frame_identities_match_their_names(self):
        self.assertEqual(_saved_frame(NO_BADGE_PATH).sha256, NO_BADGE_SHA)
        self.assertEqual(_saved_frame(TWO_BADGE_PATH).sha256, TWO_BADGE_SHA)

    def test_no_badge_frame_is_a_clean_known_baseline(self):
        frame = _saved_frame(NO_BADGE_PATH)
        observation = MarkerObservation.seen(frame, {})
        self.assertEqual(guard_picks(observation, frame), {})

    def test_two_badge_frame_can_never_complete(self):
        frame = _saved_frame(TWO_BADGE_PATH)
        # Visually verified earlier: 1st on slot 0, 2nd on slot 1.
        observation = MarkerObservation.seen(frame, {0: {1}, 1: {2}})
        picks = guard_picks(observation, frame)
        self.assertEqual(picks, {0: {1}, 1: {2}})
        self.assertEqual(classify_picks([0, 1, 2], picks, baseline={}),
                         "missing")


@unittest.skipUnless(SAVED_FRAMES_PRESENT, "saved frames not present")
class DryRunEntryPointTests(_DryRunCase):
    """Detector output flows through DryRunTransport + LiveSession.run."""

    def test_real_two_badge_frame_never_authorizes_attack(self):
        # Frame 1 is the real no-badge control (known empty baseline);
        # frame 2 is the real two-badge frame even though the scripted UI
        # state says ATTACK_READY.  No Attack may be emitted.
        detector = LookupMarkerDetector({
            NO_BADGE_SHA: {},
            TWO_BADGE_SHA: {0: {1}, 1: {2}},
        })
        transport, result, records = self._run(
            [NO_BADGE_PATH, TWO_BADGE_PATH],
            [_card_state(), _attack_ready_state()],
            detector, _gated_config(timeout_ms=0))
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)
        self.assertEqual(records[0]["turn"], 1)
        wait = records[0]["post_card_wait"]
        # "missing" proves the detector's two-badge map reached the guard.
        self.assertIn("missing", wait["marker_verdicts"])
        self.assertFalse(wait["marker_verified"])

    def test_synthetic_three_badge_positive_emits_attack(self):
        # SYNTHETIC: a generated blank image whose identity is mapped to an
        # injected three-badge observation.  This tests plumbing, not
        # recognition.  The baseline is the real no-badge frame.
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        synthetic_path = os.path.join(tmp, "synthetic-three-badge.png")
        cv2.imwrite(synthetic_path, np.zeros((768, 1024, 3), np.uint8))
        with open(synthetic_path, "rb") as handle:
            synthetic_sha = hashlib.sha256(handle.read()).hexdigest()
        detector = LookupMarkerDetector({
            NO_BADGE_SHA: {},
            synthetic_sha: SYNTH_THREE,
        })
        transport, result, records = self._run(
            [NO_BADGE_PATH, synthetic_path],
            [_card_state(), _attack_ready_state()],
            detector, _gated_config(timeout_ms=0))
        self.assertEqual(transport.recorded_taps, CARD_SLOTS + [ATTACK])
        self.assertFalse(result.parked)
        wait = records[0]["post_card_wait"]
        self.assertTrue(wait["marker_verified"])
        self.assertIn("complete", wait["marker_verdicts"])

    def test_untrustworthy_detector_output_never_authorizes_attack(self):
        for name, detector in (
                ("null", NullMarkerDetector()),
                ("ambiguous", AmbiguousMarkerDetector()),
                ("wrong-identity", WrongIdentityMarkerDetector()),
                ("raising", RaisingMarkerDetector())):
            with self.subTest(detector=name):
                transport, result, records = self._run(
                    [NO_BADGE_PATH, TWO_BADGE_PATH],
                    [_card_state(), _attack_ready_state()],
                    detector, _gated_config(timeout_ms=0))
                self.assertEqual(transport.recorded_taps, CARD_SLOTS, name)
                self.assertNotIn(ATTACK, transport.recorded_taps, name)
                self.assertTrue(result.parked, name)
                self.assertEqual(records[0]["turn"], 1, name)

    def test_gate_disabled_keeps_legacy_behaviour(self):
        # Default config: the detector is never consulted and the
        # pre-existing Attack bridge behaviour is unchanged.
        transport, result, records = self._run(
            [NO_BADGE_PATH, TWO_BADGE_PATH],
            [_card_state(), _attack_ready_state()],
            NullMarkerDetector(), config_module.default_config())
        self.assertEqual(transport.recorded_taps, CARD_SLOTS + [ATTACK])
        self.assertFalse(records[0]["post_card_wait"]["marker_required"])


if __name__ == "__main__":
    unittest.main()
