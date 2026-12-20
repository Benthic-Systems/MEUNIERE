"""Validate a proposed D-5 authorization record (offline only).

A D-5 record is the document that would accompany an explicit MASTER
authorization for one D-2 combined-validation session.  This tool checks
its SHAPE and INTERNAL CONSISTENCY: required fields, scope, operator and
session, validity window, base-disk and plan hashes, workload and AP cap,
and quiet-window references.  It rejects incomplete, expired, mismatched
and placeholder records.

Record validation is NOT MASTER approval.  A record is a claim about an
approval; this tool cannot verify that the approval exists, cannot contact
MASTER, and NEVER grants authorization.  Exit 0 means only "the record is
well formed and in scope" - the authorization reference must still be
checked against the real approval record by the operator.

Stage-A, D-2 and the 70 s capture remain separate, withheld decisions.

No VM, adb, socket, subprocess or capture is used.  Stdlib only.

Usage:
    python tools/d5_authorization.py check --record d5.json \\
        [--now 2026-12-18T21:00:00Z] \\
        [--base-disk PATH] [--plan PATH]

Exit codes: 0 record valid (no authorization granted), 1 any error,
2 argparse usage error.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone

SCHEMA_VERSION = "d5-authorization-record/1"
ACTIVITY = "d2_combined_validation"
STAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
STAMP_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
PLAN_SCHEMA_VERSION = "d2-combined-runner/1"
PLAN_STATUS = "PLAN_ONLY_NOT_AUTHORIZATION"
PLAN_SESSION_KEYS = frozenset((
    "authorization_reference", "operator", "account_base_disk", "serial",
    "qmp_transport", "workload",
))
PLAN_WORKLOAD_KEYS = frozenset((
    "quest", "wave", "party", "speed_policy", "quiet_window", "ap_budget_cap",
))
LOOPBACK_SERIAL = re.compile(r"^127\.0\.0\.1:[0-9]+$")

TOP_KEYS = frozenset((
    "schema_version", "authorization_reference", "scope", "operator",
    "session", "issued_at", "expires_at", "prereg_version", "base_disk",
    "plan", "workload", "quiet_window", "confirmations",
))
SCOPE_KEYS = frozenset(("activity", "stage_a", "seventy_second_capture"))
FILE_REF_KEYS = frozenset(("path", "sha256"))
WORKLOAD_KEYS = frozenset(("quest", "wave", "party", "speed_policy",
                          "ap_budget_cap"))
QUIET_WINDOW_KEYS = frozenset(("reference", "rules"))
CONFIRMATION_KEYS = frozenset(("one_vm_one_operator",
                              "no_live_user_session_interrupted"))

# Same unresolved-token family as the D-2 harness, plus generic filler.
PLACEHOLDERS = frozenset((
    "UNRESOLVED", "TBD", "TBA", "PENDING", "NONE", "N/A", "NA", "NULL",
    "NOT APPROVED", "NOT_APPROVED", "NOT AUTHORIZED", "NOT_AUTHORIZED",
    "UNAPPROVED", "PLACEHOLDER", "TODO", "EXAMPLE",
))

# Reject unfilled template fields, including embedded substitutions.
TEMPLATE_PLACEHOLDER = re.compile(
    r"\$\{[^{}\r\n]+\}|<[^<>\r\n]+>|&lt;[^&\r\n]+&gt;|"
    r"\[(?:ENTER|INSERT|REPLACE|TODO|TBD|TBA|PENDING|UNRESOLVED|PLACEHOLDER)\b[^\]\r\n]*\]", re.IGNORECASE)

_CHUNK = 1 << 20


class RecordError(ValueError):
    """Raised when the record file cannot be read or parsed."""


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_hex64(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def _is_placeholder(value):
    normalized = " ".join(value.strip().upper().replace("-", "_").split())
    if normalized in PLACEHOLDERS or TEMPLATE_PLACEHOLDER.search(value):
        return True
    if re.match(r"^(?:UNRESOLVED|TBD|TBA|PENDING|PLACEHOLDER|TODO)\s*[:=]", normalized):
        return True
    return not any(c.isalnum() for c in normalized)


def _check_text(value, label, errors):
    if not isinstance(value, str) or not value.strip():
        errors.append("%s missing/empty (non-empty string required)" % label)
        return False
    if _is_placeholder(value):
        errors.append("%s is a placeholder %r (resolved value required)"
                      % (label, value))
        return False
    return True


def _parse_stamp(value):
    if not isinstance(value, str) or not STAMP_PATTERN.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, STAMP_FORMAT).replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def _check_stamp(value, label, errors):
    parsed = _parse_stamp(value)
    if parsed is None:
        errors.append("%s missing/invalid (expected %s)"
                      % (label, "YYYY-MM-DDTHH:MM:SSZ"))
    return parsed


def _check_object(value, label, keys, errors):
    if not isinstance(value, dict):
        errors.append("%s must be an object" % label)
        return None
    missing = sorted(keys - set(value))
    unknown = sorted(set(value) - keys)
    if missing:
        errors.append("%s missing required fields: %s" % (label, missing))
    if unknown:
        errors.append("%s has unknown fields: %s" % (label, unknown))
    return value


def _check_file_ref(value, label, actual_path, errors):
    ref = _check_object(value, label, FILE_REF_KEYS, errors)
    if ref is None:
        return
    path_ok = _check_text(ref.get("path"), label + ".path", errors)
    digest = ref.get("sha256")
    if not _is_hex64(digest):
        errors.append("%s.sha256 missing/invalid (64 lowercase hex required)"
                      % label)
        digest = None
    if actual_path is not None:
        # Relative paths in both the record and CLI are relative to the
        # process working directory. Resolve symlinks and normalize case
        # according to the host OS before comparing.
        try:
            if path_ok:
                recorded = os.path.normcase(os.path.realpath(ref["path"]))
                supplied = os.path.normcase(os.path.realpath(actual_path))
                if recorded != supplied:
                    errors.append("%s path mismatch: record %r != supplied %r"
                                  % (label, ref["path"], actual_path))
            if not os.path.isfile(actual_path):
                errors.append("%s: file not found: %r" % (label, actual_path))
            elif digest is not None:
                actual = sha256_file(actual_path)
                if actual != digest:
                    errors.append("%s sha256 mismatch: record %s != file %s (%r)"
                                  % (label, digest, actual, actual_path))
        except (OSError, ValueError) as exc:
            errors.append("%s: cannot read %r: %s: %s"
                          % (label, actual_path, type(exc).__name__, exc))


def _check_plan(plan, record, errors):
    """Check selected plan header/session fields, not the full plan schema."""
    if not isinstance(plan, dict):
        errors.append("plan document must be a JSON object")
        return
    if plan.get("schema_version") != PLAN_SCHEMA_VERSION:
        errors.append("plan.schema_version must be %r, got %r"
                      % (PLAN_SCHEMA_VERSION, plan.get("schema_version")))
    if plan.get("status") != PLAN_STATUS:
        errors.append("plan.status must be %r, got %r"
                      % (PLAN_STATUS, plan.get("status")))
    for flag in ("plan_only", "not_authorization", "not_guest_evidence"):
        if plan.get(flag) is not True:
            errors.append("plan.%s must be exactly true" % flag)

    session = plan.get("session")
    if not isinstance(session, dict):
        errors.append("plan.session missing/invalid (object required)")
        return
    missing = sorted(PLAN_SESSION_KEYS - set(session))
    if missing:
        errors.append("plan.session missing required fields: %s" % missing)
    serial = session.get("serial")
    if not isinstance(serial, str) or not LOOPBACK_SERIAL.match(serial):
        errors.append("plan.session.serial must be a loopback ADB serial "
                      "127.0.0.1:<port>, got %r" % (serial,))
    if session.get("qmp_transport") != "stdio":
        errors.append("plan.session.qmp_transport must be 'stdio', got %r"
                      % (session.get("qmp_transport"),))
    workload = session.get("workload")
    if not isinstance(workload, dict):
        errors.append("plan.session.workload missing/invalid (object required)")
        workload = {}
    else:
        wmissing = sorted(PLAN_WORKLOAD_KEYS - set(workload))
        if wmissing:
            errors.append("plan.session.workload missing required fields: %s"
                          % wmissing)
        cap = workload.get("ap_budget_cap")
        if not isinstance(cap, int) or isinstance(cap, bool) or cap < 0:
            errors.append("plan.session.workload.ap_budget_cap "
                          "missing/invalid (non-negative integer required; "
                          "booleans rejected)")

    base = record.get("base_disk") if isinstance(record.get("base_disk"), dict) else {}
    rec_workload = record.get("workload") if isinstance(record.get("workload"), dict) else {}
    quiet = record.get("quiet_window") if isinstance(record.get("quiet_window"), dict) else {}
    comparisons = (
        ("plan.session.authorization_reference",
         session.get("authorization_reference"),
         record.get("authorization_reference")),
        ("plan.session.operator", session.get("operator"),
         record.get("operator")),
        ("plan.session.account_base_disk", session.get("account_base_disk"),
         base.get("path")),
        ("plan.session.workload.quest", workload.get("quest"),
         rec_workload.get("quest")),
        ("plan.session.workload.wave", workload.get("wave"),
         rec_workload.get("wave")),
        ("plan.session.workload.party", workload.get("party"),
         rec_workload.get("party")),
        ("plan.session.workload.speed_policy", workload.get("speed_policy"),
         rec_workload.get("speed_policy")),
        ("plan.session.workload.quiet_window", workload.get("quiet_window"),
         quiet.get("reference")),
        ("plan.session.workload.ap_budget_cap", workload.get("ap_budget_cap"),
         rec_workload.get("ap_budget_cap")),
    )
    for label, plan_value, record_value in comparisons:
        if plan_value != record_value:
            errors.append("%s %r does not match the D-5 record value %r"
                          % (label, plan_value, record_value))


def validate_record(record, now=None, base_disk_path=None, plan_path=None,
                    plan_document=None):
    """Return a list of errors for ``record`` (empty = well formed).

    ``now`` overrides the current UTC time; ``base_disk_path`` and
    ``plan_path`` are the files whose resolved paths and hashes must match.
    ``plan_document`` is the parsed rendered plan: selected header and
    session fields are checked against the record, not the full schema.
    """
    errors = []
    if not isinstance(record, dict):
        return ["record must be a JSON object"]
    missing = sorted(TOP_KEYS - set(record))
    unknown = sorted(set(record) - TOP_KEYS)
    if missing:
        errors.append("missing required fields: %s" % missing)
    if unknown:
        errors.append("unknown fields: %s" % unknown)

    if record.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version must be %r, got %r"
                      % (SCHEMA_VERSION, record.get("schema_version")))
    _check_text(record.get("authorization_reference"),
                "authorization_reference", errors)
    _check_text(record.get("operator"), "operator", errors)
    _check_text(record.get("session"), "session", errors)
    _check_text(record.get("prereg_version"), "prereg_version", errors)

    scope = _check_object(record.get("scope"), "scope", SCOPE_KEYS, errors)
    if scope is not None:
        if scope.get("activity") != ACTIVITY:
            errors.append("scope.activity must be %r, got %r"
                          % (ACTIVITY, scope.get("activity")))
        for key in ("stage_a", "seventy_second_capture"):
            if scope.get(key) is not False:
                errors.append("scope.%s must be exactly false (out of scope)"
                              % key)

    issued = _check_stamp(record.get("issued_at"), "issued_at", errors)
    expires = _check_stamp(record.get("expires_at"), "expires_at", errors)
    if issued is not None and expires is not None:
        if expires <= issued:
            errors.append("expires_at must be after issued_at")
        else:
            current = now if now is not None else datetime.now(timezone.utc)
            if current >= expires:
                errors.append("record EXPIRED: expires_at %s <= now %s"
                              % (record.get("expires_at"),
                                 current.strftime(STAMP_FORMAT)))
            elif current < issued:
                errors.append("record not yet valid: issued_at %s > now %s"
                              % (record.get("issued_at"),
                                 current.strftime(STAMP_FORMAT)))

    _check_file_ref(record.get("base_disk"), "base_disk", base_disk_path,
                    errors)
    _check_file_ref(record.get("plan"), "plan", plan_path, errors)
    # A --plan whose JSON is null parses to None: that must still be
    # rejected, so run the plan check whenever a plan path was supplied.
    if plan_document is not None or plan_path is not None:
        _check_plan(plan_document, record, errors)

    workload = _check_object(record.get("workload"), "workload",
                             WORKLOAD_KEYS, errors)
    if workload is not None:
        for key in ("quest", "wave", "party", "speed_policy"):
            _check_text(workload.get(key), "workload." + key, errors)
        cap = workload.get("ap_budget_cap")
        if not isinstance(cap, int) or isinstance(cap, bool) or cap < 0:
            errors.append("workload.ap_budget_cap missing/invalid "
                          "(non-negative integer required)")

    quiet = _check_object(record.get("quiet_window"), "quiet_window",
                          QUIET_WINDOW_KEYS, errors)
    if quiet is not None:
        _check_text(quiet.get("reference"), "quiet_window.reference", errors)
        _check_text(quiet.get("rules"), "quiet_window.rules", errors)

    confirmations = _check_object(record.get("confirmations"),
                                  "confirmations", CONFIRMATION_KEYS, errors)
    if confirmations is not None:
        for key in sorted(CONFIRMATION_KEYS):
            if confirmations.get(key) is not True:
                errors.append("confirmations.%s must be exactly true" % key)
    return errors


def _reject_duplicate_keys(pairs):
    """object_pairs_hook: reject a repeated key in ANY JSON object."""
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise RecordError("duplicate JSON key %r" % (key,))
        seen[key] = value
    return seen


def load_json_strict(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle, object_pairs_hook=_reject_duplicate_keys)
    except FileNotFoundError:
        raise RecordError("file not found: %r" % (path,))
    except RecordError:
        raise
    except (OSError, ValueError) as exc:
        raise RecordError("cannot read %r: %s: %s"
                         % (path, type(exc).__name__, exc))


def load_record(path):
    return load_json_strict(path)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Validate a proposed D-5 authorization record "
                    "(offline; never grants authorization).")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="validate one record document")
    check.add_argument("--record", required=True)
    check.add_argument("--now", default=None,
                       help="override current UTC time (YYYY-MM-DDTHH:MM:SSZ)")
    check.add_argument("--base-disk", default=None,
                       help="actual base disk whose SHA-256 must match")
    check.add_argument("--plan", default=None,
                       help="actual rendered plan whose SHA-256 must match; "
                            "selected header and session fields are checked against the record")
    args = parser.parse_args(argv)

    now = None
    if args.now is not None:
        now = _parse_stamp(args.now)
        if now is None:
            print("ERROR: --now must be YYYY-MM-DDTHH:MM:SSZ", file=sys.stderr)
            return 1
    try:
        record = load_record(args.record)
        plan_document = (load_json_strict(args.plan)
                         if args.plan is not None else None)
    except RecordError as exc:
        print("ERROR: " + str(exc), file=sys.stderr)
        return 1
    errors = validate_record(record, now=now, base_disk_path=args.base_disk,
                             plan_path=args.plan, plan_document=plan_document)
    if errors:
        for error in errors:
            print("ERROR: " + error, file=sys.stderr)
        print("RECORD REJECTED: no authorization is granted.", file=sys.stderr)
        return 1
    print("RECORD VALID: well formed, in scope and internally consistent.")
    print("This validates the record only. It is NOT MASTER approval and "
          "grants no authorization;")
    print("Stage-A, D-2 and the 70 s capture remain separate, withheld "
          "decisions.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
