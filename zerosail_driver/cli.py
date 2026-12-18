"""Command line interface: dryrun, live, selftest, config-validate.

No GUI, no web server.  The ``dryrun`` command consumes recorded frames
only; it never spawns adb.  The ``live`` command is the only command that
may spawn adb, and only with the explicit ``--i-understand-live`` flag plus
the config consent gates open.
"""

import argparse
import json
import os
import sys
import time
import unittest
from pathlib import Path

from . import config as config_module
from . import live as live_module
from .audit import AuditLog
from .constants import PINNED_SERIAL
from .detection import DetectionError, Detector
from .driver import Driver
from .transport import AdbTransport, DryRunTransport, TransportError, TransportRefused

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATES = REPO_ROOT / "templates"
TESTS_DIR = REPO_ROOT / "tests"


def resolve_frames(path):
    """Expand --frames into an ordered list of frame paths.

    Accepts a single image, a directory of PNGs (sorted), a TSV with an
    ``abs_path`` column (e.g. the labelled selection.tsv) or a plain text
    file with one path per line.
    """
    path = Path(path)
    if path.is_dir():
        frames = sorted(str(p) for p in path.glob("*.png"))
        if not frames:
            raise SystemExit("no PNG frames in directory %r" % str(path))
        return frames
    suffix = path.suffix.lower()
    if suffix in (".png", ".jpg", ".jpeg"):
        return [str(path)]
    if suffix == ".tsv":
        lines = path.read_text(encoding="utf-8").splitlines()
        if not lines:
            raise SystemExit("empty TSV %r" % str(path))
        header = lines[0].split("\t")
        if "abs_path" not in header:
            raise SystemExit("TSV %r has no abs_path column" % str(path))
        column = header.index("abs_path")
        return [row.split("\t")[column] for row in lines[1:] if row.strip()]
    if suffix in (".txt", ".list"):
        return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()]
    raise SystemExit("unsupported --frames input %r" % str(path))


def cmd_dryrun(args):
    cfg = config_module.load_config(args.config)
    templates = args.templates or cfg["templates_dir"] or str(DEFAULT_TEMPLATES)
    frames = resolve_frames(args.frames)
    if args.limit:
        frames = frames[:args.limit]
    out_dir = Path(args.out)
    decisions_dir = out_dir / "decisions"
    decisions_dir.mkdir(parents=True, exist_ok=True)
    audit_path = out_dir / "audit.jsonl"
    detector = Detector(templates, cfg["thresholds"],
                        results_template=cfg["results_dismiss"]["template"])
    transport = DryRunTransport(frames)
    with AuditLog(str(audit_path), dry_run=True) as audit_log:
        driver = Driver(cfg, transport, detector, audit_log,
                        decision_dir=str(decisions_dir))
        result = driver.run()
    summary = {
        "audit_log": str(audit_path),
        "audit_lines": audit_log.count,
        "decision_dir": str(decisions_dir),
        "dry_run": True,
        "taps": [list(tap) for tap in transport.recorded_taps],
        "result": result.to_json(),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def cmd_live(args):
    """Drive the current guest over pinned adb.

    This is the only command that may spawn adb.  It refuses closed unless
    the explicit consent flag and both config consent gates are open, and
    np-aware is refused until NP-charged detection is calibrated.
    """
    try:
        cfg = config_module.load_config(args.config)
    except config_module.ConfigError as exc:
        for message in exc.messages:
            print("ERROR: " + message, file=sys.stderr)
        return 2
    try:
        live_module.check_live_preconditions(cfg, args.i_understand_live)
    except live_module.LiveRefused as exc:
        print("REFUSED: " + str(exc), file=sys.stderr)
        return 2
    if args.max_steps < 1:
        print("ERROR: --max-steps must be >= 1", file=sys.stderr)
        return 2

    templates = cfg["templates_dir"] or str(DEFAULT_TEMPLATES)
    if args.frames_out:
        frames_out = Path(args.frames_out)
        out_dir = frames_out
    else:
        frames_out = None
        out_dir = Path("live-%s" % time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    out_dir.mkdir(parents=True, exist_ok=True)
    audit_path = out_dir / "audit.jsonl"

    try:
        detector = Detector(templates, cfg["thresholds"],
                            results_template=cfg["results_dismiss"]["template"])
        transport = AdbTransport(cfg["consent"],
                                 timeout_ms=cfg["adb_timeout_ms"])
    except (TransportRefused, DetectionError) as exc:
        print("REFUSED: " + str(exc), file=sys.stderr)
        return 2

    with AuditLog(str(audit_path), dry_run=False) as audit_log:
        session = live_module.LiveSession(
            cfg, transport, detector, audit_log,
            frames_out=frames_out, max_steps=args.max_steps)
        try:
            result = session.run()
        except (TransportError, DetectionError) as exc:
            print("ERROR: " + str(exc), file=sys.stderr)
            return 1

    summary = {
        "audit_log": str(audit_path),
        "audit_lines": audit_log.count,
        "frames_out": str(frames_out) if frames_out else None,
        "device": PINNED_SERIAL,
        "max_steps": args.max_steps,
        "result": result.to_json(),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def cmd_config_validate(args):
    try:
        cfg = config_module.load_config(args.config)
    except config_module.ConfigError as exc:
        for message in exc.messages:
            print("ERROR: " + message, file=sys.stderr)
        return 1
    print("OK: " + args.config)
    print(config_module.config_to_json(cfg), end="")
    return 0


def cmd_selftest(args):
    if not TESTS_DIR.is_dir():
        print("ERROR: tests directory not found at %r" % str(TESTS_DIR),
              file=sys.stderr)
        return 1
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(TESTS_DIR),
                            top_level_dir=str(REPO_ROOT))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


def build_parser():
    parser = argparse.ArgumentParser(
        prog="zerosail-driver",
        description="MEUNIERE host-side FGO battle driver "
                    "(dry-run by default; live only with explicit consent).")
    sub = parser.add_subparsers(dest="command", required=True)

    dry = sub.add_parser("dryrun", help="replay recorded frames without adb")
    dry.add_argument("--frames", required=True,
                     help="PNG, directory of PNGs, TSV with abs_path column, or path list")
    dry.add_argument("--config", required=True, help="driver config JSON")
    dry.add_argument("--out", required=True, help="output directory")
    dry.add_argument("--templates", default=None, help="template directory override")
    dry.add_argument("--limit", type=int, default=0, help="process at most N frames")
    dry.set_defaults(func=cmd_dryrun)

    live = sub.add_parser(
        "live", help="drive the current guest over pinned adb (UNVALIDATED)")
    live.add_argument("--config", required=True, help="driver config JSON")
    live.add_argument("--frames-out", default=None,
                      help="directory for saved frames and audit.jsonl "
                           "(default: live-<UTC>/ with audit only)")
    live.add_argument("--max-steps", type=int, default=1,
                      help="stop after N processed frames (default 1)")
    live.add_argument("--i-understand-live", action="store_true",
                      help="explicit consent to drive the real guest")
    live.set_defaults(func=cmd_live)

    validate = sub.add_parser("config-validate", help="validate a config file")
    validate.add_argument("--config", required=True)
    validate.set_defaults(func=cmd_config_validate)

    selftest = sub.add_parser("selftest", help="run the unit test suite")
    selftest.set_defaults(func=cmd_selftest)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "dryrun":
        os.makedirs(args.out, exist_ok=True)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
