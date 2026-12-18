"""Deterministic deadline tests for the post-card poll (fake clock).

The post-card wait must be bounded by wall time, not by the sum of its
sleeps: screencap and detection cost real time too.  These tests inject a
fake monotonic clock so every scenario is exact and runs instantly.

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
    STATE_ATTACK_READY, STATE_CARD_SELECTION, CardDetection, FrameState,
    Match)
from zerosail_driver.live import LiveSession
from zerosail_driver.marker_detect import MarkerObservation
from zerosail_driver.transport import Frame, FramesExhausted, TransportError

CARD_SLOTS = [(130, 520), (320, 520), (510, 520)]
ATTACK = (915, 590)
FRESH_THREE = {0: {1}, 1: {2}, 2: {3}}


class FakeClock:
    """Monotonic fake clock: sleeps and work advance it explicitly."""

    def __init__(self, start=1000.0):
        self.now = float(start)
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        if seconds < 0:
            raise AssertionError("negative sleep %r" % (seconds,))
        self.sleeps.append(seconds)
        self.now += seconds

    def work(self, seconds):
        self.now += seconds


class CostedTransport:
    """Replays frames and charges screencap time to the fake clock."""

    is_dry_run = True
    serial = "fake-127.0.0.1:5556"

    def __init__(self, clock, frames, screencap_cost=0.0, fail_at=None,
                 fail_exc=None):
        self.clock = clock
        self._frames = list(frames)
        self.screencap_cost = screencap_cost
        self.fail_at = fail_at
        self.fail_exc = fail_exc
        self._calls = 0
        self._taps = []

    def connect(self):
        pass

    def screencap(self):
        self._calls += 1
        if self.fail_at is not None and self._calls >= self.fail_at:
            if self.fail_exc is not None:
                raise self.fail_exc
            raise TransportError(
                "adb exec-out screencap -p timed out after 30000 ms")
        self.clock.work(self.screencap_cost)
        if len(self._frames) > 1:
            return self._frames.pop(0)
        return self._frames[0]

    def tap(self, x, y):
        self._taps.append((int(x), int(y)))

    @property
    def recorded_taps(self):
        return list(self._taps)


class CostedDetector:
    """Scripted states (last repeats), charging detect time to the clock."""

    def __init__(self, clock, states, detect_cost=0.0):
        self.clock = clock
        self._states = list(states)
        self.detect_cost = detect_cost

    def detect(self, image, np_charge_threshold=55.0):
        self.clock.work(self.detect_cost)
        if len(self._states) > 1:
            return self._states.pop(0)
        return self._states[0]


class TickClock:
    """Clock that advances on every read.

    Exposes the dispatch race: time can pass between the poll's final
    deadline check and the Attack dispatch without any sleep.  The test
    using it relies on the current read sequence (start, pre-poll,
    post-marker, dispatch), so adding or removing a clock read will
    change its arithmetic.
    """

    def __init__(self, step, start=0.0):
        self.now = float(start)
        self.step = step
        self.sleeps = []

    def monotonic(self):
        self.now += self.step
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def work(self, seconds):
        self.now += seconds


class CostedMarkerDetector:
    """Marker fixture that charges its (simulated) recognition time."""

    def __init__(self, clock, cost, observations):
        self.clock = clock
        self.cost = cost
        self._observations = list(observations)

    def detect(self, frame):
        self.clock.work(self.cost)
        value = (self._observations.pop(0)
                 if len(self._observations) > 1 else self._observations[0])
        if value is None:
            return MarkerObservation.unreadable(frame, "fixture: no evidence")
        return MarkerObservation.seen(frame, value)


class ReadyAfterDetector:
    """Reports ATTACK_READY only once the fake clock reaches ``ready_at``."""

    def __init__(self, clock, ready_at):
        self.clock = clock
        self.ready_at = ready_at
        self.detect_times = []

    def detect(self, image, np_charge_threshold=55.0):
        self.detect_times.append(self.clock.now)
        if self.clock.now >= self.ready_at:
            return _attack_ready_state()
        return _card_state()


def _card(slot):
    return CardDetection(
        slot=slot, color="Arts",
        color_scores={"Arts": Match(0.0, 0, 0)},
        color_match=Match(0.0, 0, 0),
        weak=Match(1.0, 0, 0), resist=Match(1.0, 0, 0), overlay=None)


def _card_state():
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


def _frame(name):
    identity = hashlib.sha256(name.encode("ascii")).hexdigest()
    return Frame(np.zeros((768, 1024, 3), np.uint8), name, identity)


def _config(render_wait_ms, timeout_ms, settle_ms=0):
    cfg = config_module.default_config()
    cfg["render_wait_ms"] = render_wait_ms
    cfg["tap_delay_ms"] = 0
    cfg["pre_attack_settle_ms"] = settle_ms
    cfg["post_card_timeout_ms"] = timeout_ms
    return cfg


class _DeadlineCase(unittest.TestCase):

    def _run(self, states, render_wait_ms, timeout_ms, screencap_cost=0.0,
             detect_cost=0.0, settle_ms=0, clock=None, detector=None,
             gate=False, marker_detector=None, transport=None):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        audit_path = os.path.join(tmp, "audit.jsonl")
        clock = clock if clock is not None else FakeClock()
        if transport is None:
            transport = CostedTransport(clock, [_frame("screen.png")],
                                        screencap_cost=screencap_cost)
        if detector is None:
            detector = CostedDetector(clock, states, detect_cost=detect_cost)
        cfg = _config(render_wait_ms, timeout_ms, settle_ms)
        if gate:
            cfg["marker_confirm"]["enabled"] = True
        with AuditLog(audit_path, dry_run=True) as audit_log:
            session = LiveSession(
                cfg, transport, detector, audit_log, max_steps=1,
                sleep=clock.sleep, clock=clock.monotonic,
                marker_detector=marker_detector)
            result = session.run()
        with open(audit_path, "r", encoding="ascii") as handle:
            records = [json.loads(line) for line in handle]
        return clock, transport, result, records


class DeadlineTests(_DeadlineCase):

    def test_slow_polling_counts_processing_time(self):
        # Each poll costs 375 ms (250 screencap + 125 detect) while the
        # poll interval is 500 ms and the budget is 1000 ms.  Sleep
        # counting would report 1000 ms after more polls; the wall
        # deadline reports the truth and stops at 1250 ms.
        clock, transport, result, records = self._run(
            [_card_state()], render_wait_ms=500, timeout_ms=1000,
            screencap_cost=0.25, detect_cost=0.125)
        wait = records[0]["post_card_wait"]
        self.assertEqual(wait["polls"], 2)
        self.assertEqual(wait["elapsed_ms"], 1250)
        self.assertGreaterEqual(wait["elapsed_ms"], 1000)
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)
        self.assertTrue(records[0]["action"]["park"])
        self.assertIn("post-card wait", records[0]["action"]["reason"])

    def test_deadline_expiry_clips_the_final_sleep(self):
        # 750 ms budget, 500 ms interval: the second sleep may only be
        # 250 ms, and no third poll starts at the deadline.
        clock, transport, result, records = self._run(
            [_card_state()], render_wait_ms=500, timeout_ms=750)
        wait = records[0]["post_card_wait"]
        self.assertEqual(clock.sleeps, [0.5, 0.25])
        self.assertEqual(wait["polls"], 2)
        self.assertEqual(wait["elapsed_ms"], 750)
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)

    def test_settle_counts_against_the_deadline(self):
        # A 750 ms settle leaves only 250 ms of a 1000 ms budget.
        clock, transport, result, records = self._run(
            [_card_state()], render_wait_ms=500, timeout_ms=1000,
            settle_ms=750)
        wait = records[0]["post_card_wait"]
        self.assertEqual(clock.sleeps, [0.75, 0.25])
        self.assertEqual(wait["polls"], 1)
        self.assertEqual(wait["elapsed_ms"], 1000)
        self.assertTrue(result.parked)

    def test_ready_before_expiry_taps_attack_once(self):
        # First state: the pre-tap command frame; then two poll frames.
        clock, transport, result, records = self._run(
            [_card_state(), _card_state(), _attack_ready_state()],
            render_wait_ms=250, timeout_ms=1000)
        wait = records[0]["post_card_wait"]
        self.assertEqual(wait["polls"], 2)
        self.assertEqual(wait["elapsed_ms"], 250)
        self.assertEqual(transport.recorded_taps, CARD_SLOTS + [ATTACK])
        self.assertFalse(result.parked)
        self.assertFalse(records[0]["action"]["park"])
        self.assertEqual(records[0]["action"]["type"], "tap_sequence")

    def test_no_attack_after_expiry_even_if_screen_becomes_ready(self):
        # Slow polls (250 ms screencap each) against a 1000 ms budget.  The
        # pre-tap screencap ends at 1000.25, so the poll window starts there
        # and its deadline is 1001.25: make the screen ready exactly at that
        # deadline.  A sleep-counting loop keeps polling past it and at its
        # third detect (1001.5) sees the ready screen and taps Attack.  The
        # deadline must stop before any poll that late.
        clock = FakeClock()
        detector = ReadyAfterDetector(clock, ready_at=1001.25)
        clock, transport, result, records = self._run(
            None, render_wait_ms=250, timeout_ms=1000,
            screencap_cost=0.25, detect_cost=0.125,
            clock=clock, detector=detector)
        wait = records[0]["post_card_wait"]
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)
        self.assertEqual(wait["polls"], 2)
        self.assertEqual(wait["elapsed_ms"], 1000)
        # One pre-tap detection plus the in-budget polls; none at or
        # after the moment the screen became ready.
        self.assertEqual(len(detector.detect_times), wait["polls"] + 1)
        self.assertTrue(all(t < detector.ready_at
                            for t in detector.detect_times))

    def test_in_flight_poll_overrun_is_reported_not_preempted(self):
        # One screencap+detect costs 2500 ms, far past the 1000 ms budget.
        # Transport calls are synchronous and cannot be interrupted, so
        # the poll finishes; the audit reports the overrun honestly.
        clock, transport, result, records = self._run(
            [_card_state()], render_wait_ms=250, timeout_ms=1000,
            screencap_cost=2.0, detect_cost=0.5)
        wait = records[0]["post_card_wait"]
        self.assertEqual(wait["polls"], 1)
        self.assertEqual(wait["elapsed_ms"], 2500)
        self.assertGreater(wait["elapsed_ms"], 1000)
        self.assertTrue(result.parked)


class TransportTimeoutTests(_DeadlineCase):

    def test_screencap_transport_error_parks_without_attack(self):
        # The first poll's screencap raises a transport error (e.g. the adb
        # timeout): no Attack may follow and the error is recorded.
        clock = FakeClock()
        transport = CostedTransport(clock, [_frame("screen.png")],
                                    fail_at=2)
        clock, transport, result, records = self._run(
            [_card_state(), _attack_ready_state()],
            render_wait_ms=250, timeout_ms=1000, clock=clock,
            transport=transport)
        wait = records[0]["post_card_wait"]
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)
        self.assertIn("timed out", wait["transport_error"])
        self.assertEqual(wait["polls"], 0)

    def test_replay_exhaustion_during_poll_propagates(self):
        # Running out of recorded frames means a broken replay, not a
        # device condition: it must not be parked as a transport failure.
        clock = FakeClock()
        transport = CostedTransport(
            clock, [_frame("screen.png")], fail_at=2,
            fail_exc=FramesExhausted("no recorded frames left"))
        with self.assertRaises(FramesExhausted):
            self._run([_card_state(), _attack_ready_state()],
                      render_wait_ms=250, timeout_ms=1000, clock=clock,
                      transport=transport)


class StrictDeadlineTests(_DeadlineCase):
    """Expiry is enforced even for the first poll and a ready poll."""

    def _assert_parked_without_attack(self, transport, result, records,
                                      expired=True):
        self.assertEqual(transport.recorded_taps, CARD_SLOTS)
        self.assertNotIn(ATTACK, transport.recorded_taps)
        self.assertTrue(result.parked)
        wait = records[0]["post_card_wait"]
        if expired:
            self.assertTrue(wait["expired"])
        return wait

    def test_ready_exactly_at_expiry_is_rejected(self):
        # The ATTACK_READY poll finishes exactly on the deadline: it must
        # be rejected, not accepted.
        clock, transport, result, records = self._run(
            [_card_state(), _attack_ready_state()],
            render_wait_ms=250, timeout_ms=1000,
            screencap_cost=0.25, detect_cost=0.75)
        wait = self._assert_parked_without_attack(
            transport, result, records)
        self.assertEqual(wait["polls"], 1)
        self.assertEqual(wait["elapsed_ms"], 1000)
        self.assertEqual(wait["last_state"], STATE_ATTACK_READY)

    def test_ready_after_expiry_is_rejected(self):
        # The ATTACK_READY poll finishes past the deadline: rejected.
        clock, transport, result, records = self._run(
            [_card_state(), _attack_ready_state()],
            render_wait_ms=250, timeout_ms=1000,
            screencap_cost=0.25, detect_cost=1.0)
        wait = self._assert_parked_without_attack(
            transport, result, records)
        self.assertEqual(wait["polls"], 1)
        self.assertEqual(wait["elapsed_ms"], 1250)
        self.assertEqual(wait["last_state"], STATE_ATTACK_READY)

    def test_slow_marker_detection_counts_against_deadline(self):
        # The marker check runs after the ATTACK_READY detection and costs
        # 900 ms: its time counts too, so complete, verified marker
        # evidence cannot authorize Attack past the deadline.
        clock = FakeClock()
        marker = CostedMarkerDetector(clock, 0.9, [{}, FRESH_THREE])
        clock, transport, result, records = self._run(
            [_card_state(), _attack_ready_state()],
            render_wait_ms=500, timeout_ms=1000,
            screencap_cost=0.1, detect_cost=0.1,
            clock=clock, gate=True, marker_detector=marker)
        wait = self._assert_parked_without_attack(
            transport, result, records)
        self.assertTrue(wait["marker_verified"])
        self.assertEqual(wait["polls"], 1)
        self.assertEqual(wait["elapsed_ms"], 1100)

    def test_settle_consuming_the_whole_budget_rejects_before_first_poll(self):
        clock, transport, result, records = self._run(
            [_card_state()], render_wait_ms=250, timeout_ms=1000,
            settle_ms=1000)
        wait = self._assert_parked_without_attack(
            transport, result, records)
        self.assertEqual(clock.sleeps, [1.0])
        self.assertEqual(wait["polls"], 0)
        self.assertIsNone(wait["last_state"])
        self.assertEqual(wait["elapsed_ms"], 1000)

    def test_attack_dispatch_rechecks_deadline(self):
        # Each clock read advances 400 ms: the ready poll's own check
        # passes at 1200 ms, but the dispatch check reads 1600 ms, past
        # the 1000 ms deadline, so Attack must not be sent.
        tick = TickClock(step=0.4)
        clock, transport, result, records = self._run(
            [_card_state(), _attack_ready_state()],
            render_wait_ms=250, timeout_ms=1000, clock=tick)
        wait = self._assert_parked_without_attack(
            transport, result, records)
        self.assertTrue(wait["expired_before_attack"])
        self.assertIn("deadline expired before Attack dispatch",
                      records[0]["action"]["reason"])
        self.assertEqual(wait["polls"], 1)
        self.assertEqual(wait["elapsed_ms"], 800)


if __name__ == "__main__":
    unittest.main()
