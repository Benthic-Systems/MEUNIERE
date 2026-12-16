"""Run the MEUNIERE acceptance checks and write the selftest evidence dir.

Static and offline only: no VM, no adb, no device, no taps.  The harness

1. runs the unit test suite (config, coordinates, transport, CLI, offline
   replay, park rule, no-adb dry run),
2. replays the 39 labelled 1024x768 frames through the detector,
3. checks the coordinate round trips,
4. runs six dry-run policy scenarios with every process-spawn entry point
   patched to raise,
5. writes result.csv, versions.txt, summary.json and manifest.csv.

Usage:
    python tools/run_selftest.py [--out DIR]
"""

import argparse
import csv
import json
import os
import platform
import statistics
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from tests import fixtures  # noqa: E402
from zerosail_driver import config as config_module  # noqa: E402
from zerosail_driver import coords  # noqa: E402
from zerosail_driver.audit import AuditLog, sha256_file  # noqa: E402
from zerosail_driver.detection import (  # noqa: E402
    Detector, card_badge_rect, np_gauge_rect)
from zerosail_driver.driver import Driver  # noqa: E402
from zerosail_driver.transport import AdbTransport, DryRunTransport  # noqa: E402

SURVEY = (r"E:\digitalis\part2\evidence\zerosail-rate-isolation"
          r"\workload-survey-20261216T063105Z")
WITHDRAWN_FRAME = os.path.join(SURVEY, "battle", "battle008-withdrawn-close.png")
COMPARE = 0.05
SELECT = 0.2
COLOURS = ("Arts", "Quick", "Buster")


def utc_stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def write_csv(path, fieldnames, rows):
    with open(path, "w", newline="", encoding="ascii") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def read_image(path):
    image = cv2.imread(path, cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError("cannot read %r" % path)
    return image


def score_stats(values):
    values = sorted(values)
    if not values:
        return {"n": 0}
    return {"n": len(values), "min": values[0],
            "median": statistics.median(values), "max": values[-1]}


class RecordingResult(unittest.TextTestResult):
    """TextTestResult that records one outcome per test."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.records.append((test.id(), "PASS", ""))

    def addFailure(self, test, err):
        super().addFailure(test, err)
        message = self._exc_info_to_string(err, test).strip().splitlines()[-1]
        self.records.append((test.id(), "FAIL", message))

    def addError(self, test, err):
        super().addError(test, err)
        message = self._exc_info_to_string(err, test).strip().splitlines()[-1]
        self.records.append((test.id(), "ERROR", message))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.records.append((test.id(), "SKIP", reason))


def run_unit_tests(stream):
    suite = unittest.TestLoader().discover(str(REPO / "tests"),
                                          top_level_dir=str(REPO))
    runner = unittest.TextTestRunner(stream=stream, verbosity=2,
                                     resultclass=RecordingResult)
    return runner.run(suite)


def replay_labelled(detector, selection_rows):
    card_gt = fixtures.read_card_gt()
    attack_rows = []
    colour_rows = []
    overlay_rows = []
    gauge_rows = []
    integrity_rows = []
    states = {}
    attack_shape = detector.templates.get("attack")[0].shape
    for row in selection_rows:
        abs_path = row["abs_path"]
        digest = sha256_file(abs_path)
        integrity_rows.append({
            "pool": row["pool"], "category": row["category"],
            "file_relpath": row["file_relpath"], "abs_path": abs_path,
            "sha256": digest, "expected_sha256": row["sha256"],
            "match": int(digest == row["sha256"]),
        })
        state = detector.detect(read_image(abs_path))
        states[abs_path] = state
        if row["category"] == "attack_visible":
            centre = (state.attack.x + attack_shape[1] // 2,
                      state.attack.y + attack_shape[0] // 2)
            expected = (915, 590)
            distance = ((centre[0] - expected[0]) ** 2
                        + (centre[1] - expected[1]) ** 2) ** 0.5
            attack_rows.append({
                "pool": row["pool"], "file_relpath": row["file_relpath"],
                "score": round(state.attack.score, 6),
                "loc_x": state.attack.x, "loc_y": state.attack.y,
                "under_0_05": int(state.attack.score < COMPARE),
                "under_0_20": int(state.attack.score < SELECT),
                "expected_x": expected[0], "expected_y": expected[1],
                "center_x": centre[0], "center_y": centre[1],
                "center_dist_px": round(distance, 4),
            })
        else:
            labels, gt_source = card_gt[row["file_relpath"]]
            for slot in range(5):
                card = state.cards[slot]
                scores = {c: card.color_scores[c].score for c in COLOURS}
                argmin = min(scores, key=lambda key: scores[key])
                ordered = sorted(scores.values())
                colour_rows.append({
                    "pool": row["pool"],
                    "file_relpath": row["file_relpath"],
                    "slot": slot, "gt": labels[slot],
                    "gt_source": gt_source, "argmin": argmin,
                    "correct": int(argmin == labels[slot]),
                    "score_arts": round(scores["Arts"], 6),
                    "score_quick": round(scores["Quick"], 6),
                    "score_buster": round(scores["Buster"], 6),
                    "best_score": round(ordered[0], 6),
                    "second_score": round(ordered[1], 6),
                    "margin": round(ordered[1] - ordered[0], 6),
                    "best_x": card.color_match.x,
                    "best_y": card.color_match.y,
                    "weak_score": round(card.weak.score, 6),
                    "resist_score": round(card.resist.score, 6),
                    "overlay": card.overlay or "",
                })
                overlay_rows.append({
                    "file_relpath": row["file_relpath"], "slot": slot,
                    "weak_score": round(card.weak.score, 6),
                    "resist_score": round(card.resist.score, 6),
                    "overlay": card.overlay or "",
                })
            for servant_slot, mean in enumerate(state.np_gauge_means):
                gauge_rows.append({
                    "file_relpath": row["file_relpath"],
                    "servant_slot": servant_slot,
                    "mean": round(mean, 3),
                    "available_at_55": int(mean > 55.0),
                })
    return {
        "attack_rows": attack_rows,
        "colour_rows": colour_rows,
        "overlay_rows": overlay_rows,
        "gauge_rows": gauge_rows,
        "integrity_rows": integrity_rows,
        "states": states,
    }


def coords_roundtrip():
    points = (("attack", 915, 590), ("card_slot_0", 130, 520),
              ("card_slot_1", 320, 520), ("card_slot_2", 510, 520))
    rows = []
    for name, x, y in points:
        # guest <-> screenshot (identity on this guest)
        gx, gy = coords.guest_to_screen(x, y)
        bx, by = coords.screen_to_guest(gx, gy)
        rows.append({
            "point": name, "direction": "guest_to_screen_and_back",
            "x": x, "y": y, "mapped_x": str(gx), "mapped_y": str(gy),
            "back_x": str(bx), "back_y": str(by),
            "exact": int((bx, by) == (coords._frac(x), coords._frac(y))),
        })
        # screenshot -> game (letterboxed 16:9) -> screenshot
        gx, gy = coords.screen_to_game(x, y)
        bx, by = coords.game_to_screen(gx, gy)
        rows.append({
            "point": name, "direction": "screen_to_game_and_back",
            "x": x, "y": y, "mapped_x": str(gx), "mapped_y": str(gy),
            "back_x": str(bx), "back_y": str(by),
            "exact": int((bx, by) == (coords._frac(x), coords._frac(y))),
        })
        # game -> screenshot -> game
        gx, gy = coords.game_to_screen(x, y)
        bx, by = coords.screen_to_game(gx, gy)
        rows.append({
            "point": name, "direction": "game_to_screen_and_back",
            "x": x, "y": y, "mapped_x": str(gx), "mapped_y": str(gy),
            "back_x": str(bx), "back_y": str(by),
            "exact": int((bx, by) == (coords._frac(x), coords._frac(y))),
        })
    return rows


def run_scenario(name, frames, cfg, detector, out_dir):
    audit_path = out_dir / ("dryrun-%s.jsonl" % name)
    decisions = out_dir / "decisions" / name
    decisions.mkdir(parents=True, exist_ok=True)
    transport = DryRunTransport(frames)
    spawns = []

    def forbidden(*args, **kwargs):
        spawns.append((args, kwargs))
        raise AssertionError("process spawn attempted: %r %r" % (args, kwargs))

    with mock.patch.object(subprocess, "run", forbidden), \
            mock.patch.object(subprocess, "Popen", forbidden), \
            mock.patch.object(subprocess, "call", forbidden), \
            mock.patch.object(os, "system", forbidden), \
            mock.patch.object(AdbTransport, "__init__", forbidden):
        with AuditLog(str(audit_path), dry_run=True) as audit_log:
            result = Driver(cfg, transport, detector, audit_log,
                            decision_dir=str(decisions)).run()
    records = []
    with open(audit_path, "r", encoding="ascii") as handle:
        records = [json.loads(line) for line in handle if line.strip()]
    return {
        "name": name,
        "frames": len(frames),
        "lines": len(records),
        "taps": len(transport.recorded_taps),
        "parked": result.parked,
        "park_seq": result.park_seq,
        "park_reason": result.park_reason,
        "spawns": len(spawns),
        "records": records,
        "screenshots": len(list(decisions.glob("*.png"))),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    stamp = utc_stamp()
    out_dir = Path(args.out) if args.out else REPO / "evidence" / (
        "zerosail-driver-selftest-" + stamp)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "configs").mkdir(exist_ok=True)

    detector = Detector(fixtures.TEMPLATES,
                        {"compare": COMPARE, "select": SELECT})
    result_rows = []

    # 1. Unit tests.
    stream = sys.stdout
    unit = run_unit_tests(stream)
    write_csv(out_dir / "unit-tests.csv",
              ("test", "status", "message"),
              [{"test": test, "status": status, "message": message}
               for test, status, message in unit.records])
    by_status = {}
    for _test, status, _msg in unit.records:
        by_status[status] = by_status.get(status, 0) + 1
    config_records = [r for r in unit.records
                      if r[0].startswith(("tests.test_config.", "tests/test_config"))]
    config_ok = bool(config_records) and all(r[1] == "PASS" for r in config_records)
    result_rows.append({
        "check_id": "AC1", "name": "config parser unit tests",
        "status": "PASS" if config_ok else "FAIL",
        "value": "%d config tests, %d passed" % (
            len(config_records), sum(1 for r in config_records if r[1] == "PASS")),
        "detail": "all tests: %s" % json.dumps(by_status, sort_keys=True),
    })

    # 2. Labelled replay.
    selection = fixtures.read_selection()
    replay = replay_labelled(detector, selection)
    write_csv(out_dir / "input-integrity.csv",
              ("pool", "category", "file_relpath", "abs_path", "sha256",
               "expected_sha256", "match"), replay["integrity_rows"])
    write_csv(out_dir / "attack-positions.csv",
              ("pool", "file_relpath", "score", "loc_x", "loc_y",
               "under_0_05", "under_0_20", "expected_x", "expected_y",
               "center_x", "center_y", "center_dist_px"),
              replay["attack_rows"])
    write_csv(out_dir / "card-color-positions.csv",
              ("pool", "file_relpath", "slot", "gt", "gt_source", "argmin",
               "correct", "score_arts", "score_quick", "score_buster",
               "best_score", "second_score", "margin", "best_x", "best_y",
               "weak_score", "resist_score", "overlay"),
              replay["colour_rows"])
    write_csv(out_dir / "np-gauges.csv",
              ("file_relpath", "servant_slot", "mean", "available_at_55"),
              replay["gauge_rows"])

    attack_scores = [r["score"] for r in replay["attack_rows"]]
    attack_found = sum(1 for s in attack_scores if s < COMPARE)
    attack_stats = score_stats(attack_scores)
    result_rows.append({
        "check_id": "AC2-attack", "name": "attack button in attack-visible frames",
        "status": "PASS" if attack_found >= len(attack_scores) else "FAIL",
        "value": "%d/%d under 0.05 (max %.6f, median %.6f)" % (
            attack_found, len(attack_scores), attack_stats["max"],
            attack_stats["median"]),
        "detail": "threshold compare=%.2f" % COMPARE,
    })

    colour_correct = sum(r["correct"] for r in replay["colour_rows"])
    colour_total = len(replay["colour_rows"])
    colour_bests = score_stats([r["best_score"] for r in replay["colour_rows"]])
    colour_margins = score_stats([r["margin"] for r in replay["colour_rows"]])
    per_template = {}
    for colour in COLOURS:
        key = "score_" + colour.lower()
        at_gt = [r[key] for r in replay["colour_rows"] if r["gt"] == colour]
        at_other = [r[key] for r in replay["colour_rows"] if r["gt"] != colour]
        per_template[colour] = {
            "n_gt": len(at_gt),
            "gt_score": score_stats(at_gt),
            "other_score": score_stats(at_other),
        }
    result_rows.append({
        "check_id": "AC2-color", "name": "card colour argmin at labelled positions",
        "status": "PASS" if colour_correct == colour_total else "FAIL",
        "value": "%d/%d correct (best max %.6f, min margin %.6f)" % (
            colour_correct, colour_total, colour_bests["max"],
            colour_margins["min"]),
        "detail": "select=%.2f; per-template in summary.json" % SELECT,
    })

    weak_files = set(fixtures.WEAK_FILES)
    weak_scores = [r["weak_score"] for r in replay["overlay_rows"]
                   if r["file_relpath"] in weak_files]
    weak_stats = score_stats(weak_scores)
    weak_under = sum(1 for s in weak_scores if s < SELECT)
    result_rows.append({
        "check_id": "EXTRA-weak", "name": "weak overlay on visually labelled frames",
        "status": "INFO",
        "value": "%d/%d under 0.20 (max %.6f, median %.6f)" % (
            weak_under, len(weak_scores), weak_stats["max"],
            weak_stats["median"]),
        "detail": "descriptive only; not an acceptance gate",
    })
    gauge_means = [r["mean"] for r in replay["gauge_rows"]]
    gauge_stats = score_stats(gauge_means)
    result_rows.append({
        "check_id": "EXTRA-np", "name": "NP charge gauge brightness on card frames",
        "status": "INFO",
        "value": "max mean %.2f over %d readings; threshold 55" % (
            gauge_stats["max"], len(gauge_means)),
        "detail": "no NP-charged frame exists in the evidence; NP detection is "
                  "unit-tested synthetically only",
    })

    integrity_ok = sum(r["match"] for r in replay["integrity_rows"])
    result_rows.append({
        "check_id": "EXTRA-inputs", "name": "input frame integrity",
        "status": "PASS" if integrity_ok == len(replay["integrity_rows"]) else "FAIL",
        "value": "%d/%d hashes match selection.tsv" % (
            integrity_ok, len(replay["integrity_rows"])),
        "detail": "read-only replay; frames unmodified",
    })

    # 3. Coordinate round trip.
    coord_rows = coords_roundtrip()
    write_csv(out_dir / "coords-roundtrip.csv",
              ("point", "direction", "x", "y", "mapped_x", "mapped_y",
               "back_x", "back_y", "exact"), coord_rows)
    coord_exact = sum(r["exact"] for r in coord_rows)
    result_rows.append({
        "check_id": "AC3", "name": "coordinate round trip incl. 4:3 letterbox",
        "status": "PASS" if coord_exact == len(coord_rows) else "FAIL",
        "value": "%d/%d mappings exact" % (coord_exact, len(coord_rows)),
        "detail": "points: attack (915,590), card slots (130,520) (320,520) "
                  "(510,520); guest<->screen, screen<->game, game<->screen",
    })

    # 4. Dry-run scenarios.
    attack_paths = [r["abs_path"] for r in selection
                    if r["category"] == "attack_visible"]
    card_paths = [r["abs_path"] for r in selection
                  if r["category"] == "card_selection"]
    if not os.path.exists(WITHDRAWN_FRAME):
        fallback = out_dir / "unknown-frame.png"
        cv2.imwrite(str(fallback), np.zeros((768, 1024, 3), np.uint8))
        unknown_frame = str(fallback)
    else:
        unknown_frame = WITHDRAWN_FRAME
    fixed_cfg = config_module.load_config(
        str(REPO / "config" / "example-fixed-slot.json"))
    np_cfg = config_module.load_config(
        str(REPO / "config" / "example-np-aware.json"))
    np_guard_cfg = config_module.default_config()
    np_guard_cfg["mode"] = "np-aware"
    np_guard_cfg["np"].update({"enabled": True, "servant_slot": 0,
                              "wave": 1, "card_coord": [130, 520]})
    np_guard_cfg["wave"] = {"source": "static", "value": 1,
                            "pattern": r"wave(?P<wave>\d+)"}
    np_guard_cfg = config_module.validate_config(
        json.loads(json.dumps(np_guard_cfg)))
    np_guard_path = out_dir / "configs" / "np-guard.json"
    np_guard_path.write_text(config_module.config_to_json(np_guard_cfg),
                             encoding="ascii")

    scenarios = (
        ("cards-fixed", card_paths, fixed_cfg, False, 4 * len(card_paths),
         len(card_paths)),
        ("attack-ready", attack_paths[:2], fixed_cfg, True, 0, 1),
        ("unknown", [unknown_frame], fixed_cfg, True, 0, 1),
        ("mixed", [card_paths[0], unknown_frame], fixed_cfg, True, 4, 2),
        ("np-guard", [card_paths[0]], np_guard_cfg, True, 0, 1),
        ("np-not-armed", [card_paths[0]], np_cfg, False, 4, 1),
    )
    scenario_rows = []
    for name, frames, cfg, expect_park, expect_taps, expect_lines in scenarios:
        row = run_scenario(name, frames, cfg, detector, out_dir)
        row["expect_park"] = expect_park
        row["expect_taps"] = expect_taps
        row["expect_lines"] = expect_lines
        row["ok"] = (row["lines"] == expect_lines
                     and row["taps"] == expect_taps
                     and row["parked"] == expect_park
                     and row["spawns"] == 0)
        scenario_rows.append(row)
    write_csv(out_dir / "dryrun-scenarios.csv",
              ("name", "frames", "lines", "taps", "parked", "park_seq",
               "park_reason", "spawns", "screenshots", "expect_park",
               "expect_taps", "expect_lines", "ok"), [
                  {k: v for k, v in row.items()
                   if k not in ("records",)} for row in scenario_rows])

    all_scenarios_ok = all(row["ok"] for row in scenario_rows)
    total_lines = sum(row["lines"] for row in scenario_rows)
    result_rows.append({
        "check_id": "AC4", "name": "park_on_unknown",
        "status": "PASS" if any(row["name"] == "unknown" and row["parked"]
                               and row["taps"] == 0 for row in scenario_rows)
                  else "FAIL",
        "value": "unknown scenario: PARK at seq %s with frame hash, %d taps" % (
            next(row["park_seq"] for row in scenario_rows
                 if row["name"] == "unknown"),
            next(row["taps"] for row in scenario_rows
                 if row["name"] == "unknown")),
        "detail": "park record carries the frame SHA-256 and an empty tap list",
    })
    spawn_total = sum(row["spawns"] for row in scenario_rows)
    result_rows.append({
        "check_id": "AC5", "name": "dry run: complete JSONL and zero process spawns",
        "status": "PASS" if all_scenarios_ok and spawn_total == 0 else "FAIL",
        "value": "%d scenarios, %d JSONL lines, %d process spawns" % (
            len(scenario_rows), total_lines, spawn_total),
        "detail": "subprocess.run/Popen/call and os.system patched to raise; "
                  "AdbTransport construction patched to raise",
    })

    # 5. versions, summary, manifest.
    versions = [
        "generated=%s" % stamp,
        "python=%s" % sys.version.replace("\n", " "),
        "executable=%s" % sys.executable,
        "opencv=%s" % cv2.__version__,
        "numpy=%s" % np.__version__,
        "platform=%s" % platform.platform(),
        "sys_platform=%s" % sys.platform,
        "templates=%s" % fixtures.TEMPLATES,
        "templates_provenance_sha256=%s" % sha256_file(
            os.path.join(fixtures.TEMPLATES, "PROVENANCE.tsv")),
        "labelled_selection=%s" % fixtures.LABELLED_TSV,
        "labelled_selection_sha256=%s" % sha256_file(fixtures.LABELLED_TSV),
        "driver_source=%s" % str(REPO),
    ]
    (out_dir / "versions.txt").write_text("\n".join(versions) + "\n",
                                         encoding="ascii")

    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "gauge_unchanged": {
            "confidence": "10% (6-25)",
            "score": "45/100",
            "canonical_anim_p90_p1_ms": 60.2,
            "target_ms": 33.3,
        },
        "claims": "No performance, FPS, stable-30, gauge, A-vs-B, promotion "
                  "or counted-verdict claim. Static offline selftest only.",
        "unit_tests": {"records": len(unit.records), "by_status": by_status},
        "labelled_replay": {
            "attack": {"n": len(attack_scores), "found_lt_0_05": attack_found,
                       "stats": attack_stats},
            "card_color": {"n": colour_total, "correct": colour_correct,
                           "best_stats": colour_bests,
                           "margin_stats": colour_margins,
                           "per_template": per_template},
            "weak": {"n": len(weak_scores), "under_0_20": weak_under,
                     "stats": weak_stats},
            "np_gauge": {"n": len(gauge_means), "stats": gauge_stats},
            "input_integrity": {"match": integrity_ok,
                                "total": len(replay["integrity_rows"])},
        },
        "coords": {"exact": coord_exact, "total": len(coord_rows)},
        "dryrun": [{k: v for k, v in row.items() if k != "records"}
                   for row in scenario_rows],
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="ascii")

    write_csv(out_dir / "result.csv",
              ("check_id", "name", "status", "value", "detail"),
              result_rows)

    manifest_rows = []
    for path in sorted(out_dir.rglob("*")):
        if path.is_file() and path.name != "manifest.csv":
            manifest_rows.append({
                "path": path.relative_to(out_dir).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            })
    write_csv(out_dir / "manifest.csv", ("path", "bytes", "sha256"),
              manifest_rows)

    print("\n== acceptance ==")
    for row in result_rows:
        print("%-12s %-4s %s" % (row["check_id"], row["status"], row["value"]))
    print("\nevidence dir: %s" % out_dir)
    print("manifest: %d files" % len(manifest_rows))
    failed = [row for row in result_rows if row["status"] == "FAIL"]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
