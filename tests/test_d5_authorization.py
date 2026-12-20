"""Offline tests for the D-5 authorization record validator.

Synthetic records only: no VM, adb, game, capture or network.  A valid
record here proves the DOCUMENT is well formed - never that MASTER
approved anything.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location(
    "d5_authorization", REPO / "tools" / "d5_authorization.py")
d5 = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(d5)

NOW = datetime(2026, 12, 18, 21, 0, tzinfo=timezone.utc)


def _record():
    return {
        "schema_version": "d5-authorization-record/1",
        "authorization_reference": "MASTER-APPROVAL-REF-2026-12-18-01",
        "scope": {"activity": "d2_combined_validation",
                  "stage_a": False, "seventy_second_capture": False},
        "operator": "operator-one",
        "session": "session-01",
        "issued_at": "2026-12-18T20:00:00Z",
        "expires_at": "2026-12-19T02:00:00Z",
        "prereg_version":
            "zerosail-d2-combined-validation-prereg-2026-12-17",
        "base_disk": {"path": "images/base.qcow2", "sha256": "a" * 64},
        "plan": {"path": "out/d2-plan.json", "sha256": "b" * 64},
        "workload": {"quest": "Fuyuki X-B", "wave": "3",
                     "party": "front line", "speed_policy": "1x HIGH",
                     "ap_budget_cap": 5},
        "quiet_window": {"reference": "QW-2026-12-18-01",
                          "rules": "no builds, no other VM, sole operator"},
        "confirmations": {"one_vm_one_operator": True,
                          "no_live_user_session_interrupted": True},
    }


def _plan():
    return {
        "schema_version": "d2-combined-runner/1",
        "status": "PLAN_ONLY_NOT_AUTHORIZATION",
        "plan_only": True,
        "not_authorization": True,
        "not_guest_evidence": True,
        "session": {
            "authorization_reference": "MASTER-APPROVAL-REF-2026-12-18-01",
            "operator": "operator-one",
            "account_base_disk": "images/base.qcow2",
            "serial": "127.0.0.1:5556",
            "qmp_transport": "stdio",
            "evidence_dir": "evidence/d2-01",
            "workload": {"quest": "Fuyuki X-B", "wave": "3",
                         "party": "front line", "speed_policy": "1x HIGH",
                         "quiet_window": "QW-2026-12-18-01",
                         "ap_budget_cap": 5},
        },
    }


class D5AuthorizationRecordTests(unittest.TestCase):

    def _errors(self, record=None, **kwargs):
        return d5.validate_record(record if record is not None else _record(),
                                  now=kwargs.pop("now", NOW), **kwargs)

    def test_valid_record_has_no_errors(self):
        self.assertEqual(self._errors(), [])

    def test_every_required_field_is_required(self):
        for key in sorted(d5.TOP_KEYS):
            with self.subTest(key=key):
                record = _record()
                del record[key]
                errors = self._errors(record)
                self.assertTrue(any(key in e for e in errors), errors)

    def test_unknown_top_level_field_is_rejected(self):
        record = _record()
        record["extra_permission"] = True
        self.assertTrue(any("unknown fields" in e
                            for e in self._errors(record)))

    def test_scope_must_be_d2_validation_only(self):
        for key, value in (("activity", "seventy_second_capture"),
                           ("stage_a", True),
                           ("seventy_second_capture", True)):
            with self.subTest(key=key):
                record = _record()
                record["scope"][key] = value
                self.assertNotEqual(self._errors(record), [])

    def test_placeholder_values_are_rejected(self):
        cases = [
            ("authorization_reference", "TBD"),
            ("operator", "UNRESOLVED"),
            ("session", "n/a"),
            ("prereg_version", "PENDING"),
        ]
        for key, value in cases:
            with self.subTest(key=key):
                record = _record()
                record[key] = value
                self.assertTrue(any("placeholder" in e
                                    for e in self._errors(record)))
        record = _record()
        record["workload"]["quest"] = "N/A"
        record["quiet_window"]["reference"] = "NOT APPROVED"
        errors = self._errors(record)
        self.assertEqual(sum("placeholder" in e for e in errors), 2)

    def test_template_placeholders_are_rejected(self):
        values = ("[ENTER EXACT QUEST]", "<quest>", "${QUEST}",
                  "&lt;quest&gt;", "UNRESOLVED: quest", "session-${ID}")
        for value in values:
            for field in ("authorization_reference", "workload.quest",
                          "workload.party", "quiet_window.reference"):
                with self.subTest(value=value, field=field):
                    record = _record()
                    parts = field.split(".")
                    target = record if len(parts) == 1 else record[parts[0]]
                    target[parts[-1]] = value
                    errors = self._errors(record)
                    self.assertTrue(any(field + " is a placeholder" in e
                                        for e in errors), errors)
        record = _record()
        record["workload"]["quest"] = "[Special Event] Chapter 1"
        record["workload"]["party"] = "Party [A]"
        self.assertEqual(self._errors(record), [])

    def test_expiry_window_is_enforced(self):
        late = datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc)
        early = datetime(2026, 12, 18, 19, 0, tzinfo=timezone.utc)
        self.assertTrue(any("EXPIRED" in e
                            for e in self._errors(now=late)))
        self.assertTrue(any("not yet valid" in e
                            for e in self._errors(now=early)))
        record = _record()
        record["expires_at"] = record["issued_at"]
        self.assertTrue(any("after issued_at" in e
                            for e in self._errors(record)))
        for bad in ("2026-12-18 20:00:00", "2026-12-18T20:00:00+00:00",
                    "2026-13-18T20:00:00Z", 20261218):
            with self.subTest(bad=bad):
                record = _record()
                record["issued_at"] = bad
                self.assertTrue(any("issued_at" in e
                                    for e in self._errors(record)))

    def test_hashes_must_be_canonical_and_match_actual_files(self):
        record = _record()
        record["base_disk"]["sha256"] = "A" * 64
        self.assertNotEqual(self._errors(record), [])
        record = _record()
        record["plan"]["sha256"] = "abc"
        self.assertNotEqual(self._errors(record), [])

        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, True))
        path = os.path.join(tmp, "plan.json")
        plan_bytes = json.dumps(_plan()).encode("utf-8")
        with open(path, "wb") as handle:
            handle.write(plan_bytes)
        digest = hashlib.sha256(plan_bytes).hexdigest()
        record = _record()
        record["plan"]["sha256"] = digest
        record["plan"]["path"] = path
        self.assertEqual(
            self._errors(record, plan_path=path,
                         plan_document=json.loads(plan_bytes)), [])
        record["plan"]["sha256"] = "b" * 64
        errors = self._errors(record, plan_path=path,
                              plan_document=json.loads(plan_bytes))
        self.assertTrue(any("sha256 mismatch" in e for e in errors), errors)
        self.assertTrue(any("file not found" in e for e in self._errors(
            _record(), plan_path=os.path.join(tmp, "missing.json"))))

    def test_file_reference_paths_must_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "base.bin"
            other = Path(tmp) / "other.bin"
            path.write_bytes(b"same bytes")
            other.write_bytes(b"same bytes")
            record = _record()
            record["base_disk"] = {"path": str(path), "sha256": d5.sha256_file(path)}
            self.assertEqual(self._errors(record, base_disk_path=str(path)), [])
            equivalent = os.path.join(tmp, ".", "base.bin")
            self.assertEqual(self._errors(record, base_disk_path=equivalent), [])
            errors = self._errors(record, base_disk_path=str(other))
            self.assertTrue(any("path mismatch" in e for e in errors), errors)

    def test_file_read_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "base.bin"
            path.write_bytes(b"data")
            record = _record()
            record["base_disk"] = {"path": str(path), "sha256": d5.sha256_file(path)}
            with mock.patch.object(d5, "sha256_file", side_effect=PermissionError("denied")):
                errors = self._errors(record, base_disk_path=str(path))
            self.assertTrue(any("cannot read" in e and "PermissionError" in e
                                for e in errors), errors)

    def test_timestamps_require_exact_width(self):
        for bad in ("2026-1-18T20:00:00Z", "2026-12-18T2:00:00Z",
                    "2026-12-18T20:0:00Z", "2026-12-18T20:00:00Z\n"):
            with self.subTest(bad=bad):
                self.assertIsNone(d5._parse_stamp(bad))
        self.assertIsNotNone(d5._parse_stamp("2026-12-18T20:00:00Z"))

    def test_workload_and_ap_cap_are_checked(self):
        for bad in (-1, True, 1.5, "5"):
            with self.subTest(bad=bad):
                record = _record()
                record["workload"]["ap_budget_cap"] = bad
                self.assertNotEqual(self._errors(record), [])
        record = _record()
        record["workload"]["party"] = ""
        self.assertNotEqual(self._errors(record), [])

    def test_quiet_window_and_confirmations_are_required(self):
        record = _record()
        del record["quiet_window"]["rules"]
        self.assertNotEqual(self._errors(record), [])
        for key in ("one_vm_one_operator", "no_live_user_session_interrupted"):
            with self.subTest(key=key):
                record = _record()
                record["confirmations"][key] = False
                self.assertNotEqual(self._errors(record), [])
        record = _record()
        record["confirmations"]["one_vm_one_operator"] = 1
        self.assertNotEqual(self._errors(record), [])

    # -- plan cross-check ---------------------------------------------

    def test_plan_header_and_session_are_checked(self):
        cases = [
            lambda p: p.__setitem__("schema_version", "other/1"),
            lambda p: p.__setitem__("status", "AUTHORIZED"),
            lambda p: p.__setitem__("plan_only", False),
            lambda p: p.pop("session"),
            lambda p: p["session"].__setitem__("serial", "192.168.2.162:5556"),
            lambda p: p["session"].__setitem__("qmp_transport", "tcp"),
            lambda p: p["session"].pop("operator"),
            lambda p: p["session"]["workload"].pop("quest"),
        ]
        for index, mutate in enumerate(cases):
            with self.subTest(case=index):
                plan = _plan()
                mutate(plan)
                self.assertNotEqual(self._errors(plan_document=plan), [])

    def test_plan_session_fields_must_match_record(self):
        self.assertEqual(self._errors(plan_document=_plan()), [])
        cases = [
            ("authorization_reference", lambda p: p["session"].__setitem__(
                "authorization_reference", "OTHER-REF")),
            ("operator", lambda p: p["session"].__setitem__(
                "operator", "someone-else")),
            ("account_base_disk", lambda p: p["session"].__setitem__(
                "account_base_disk", "images/other.qcow2")),
            ("quest", lambda p: p["session"]["workload"].__setitem__(
                "quest", "Orleans")),
            ("ap_budget_cap", lambda p: p["session"]["workload"].__setitem__(
                "ap_budget_cap", 99)),
            ("quiet_window", lambda p: p["session"]["workload"].__setitem__(
                "quiet_window", "QW-OTHER")),
        ]
        for label, mutate in cases:
            with self.subTest(field=label):
                plan = _plan()
                mutate(plan)
                errors = self._errors(plan_document=plan)
                self.assertTrue(any("does not match the D-5 record" in e
                                    for e in errors), errors)

    def test_null_plan_is_rejected(self):
        # JSON null parses to None; a supplied --plan must still be an
        # object, even when the record's hash matches the "null" bytes.
        with tempfile.TemporaryDirectory() as tmp:
            record = _record()
            plan_path = os.path.join(tmp, "plan.json")
            with open(plan_path, "w", encoding="utf-8") as handle:
                handle.write("null")
            with open(plan_path, "rb") as handle:
                record["plan"]["sha256"] = hashlib.sha256(
                    handle.read()).hexdigest()
            record["plan"]["path"] = plan_path
            record_path = self._write(tmp, record)
            code, out, err = self._cli(
                ["check", "--record", record_path, "--plan", plan_path,
                 "--now", "2026-12-18T21:00:00Z"])
        self.assertEqual(code, 1)
        self.assertIn("plan document must be a JSON object", err)
        self.assertNotIn("RECORD VALID", out)

    def test_plan_ap_cap_rejects_boolean_even_when_numerically_equal(self):
        # True == 1 in Python: a boolean cap must not match an integer cap.
        record = _record()
        record["workload"]["ap_budget_cap"] = 1
        plan = _plan()
        plan["session"]["workload"]["ap_budget_cap"] = True
        errors = self._errors(record, plan_document=plan)
        self.assertTrue(any("ap_budget_cap" in e for e in errors), errors)

    def test_plan_ap_cap_rejects_invalid_values(self):
        for bad in (False, -1, 1.5, "5", None):
            with self.subTest(bad=bad):
                plan = _plan()
                plan["session"]["workload"]["ap_budget_cap"] = bad
                errors = self._errors(plan_document=plan)
                self.assertTrue(any("ap_budget_cap" in e for e in errors),
                                errors)

    def test_duplicate_json_keys_are_rejected_at_any_depth(self):
        with tempfile.TemporaryDirectory() as tmp:
            top = os.path.join(tmp, "top.json")
            with open(top, "w", encoding="utf-8") as handle:
                handle.write('{"schema_version": "d5-authorization-record/1",'
                             ' "schema_version": "x"}')
            with self.assertRaises(d5.RecordError):
                d5.load_record(top)
            nested = os.path.join(tmp, "nested.json")
            with open(nested, "w", encoding="utf-8") as handle:
                handle.write('{"workload": {"quest": "a", "quest": "b"}}')
            with self.assertRaises(d5.RecordError):
                d5.load_json_strict(nested)
            self.assertEqual(self._cli(["check", "--record", top])[0], 1)

    # -- CLI ----------------------------------------------------------

    def _cli(self, argv):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(stderr):
            code = d5.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def _write(self, tmp, record):
        path = os.path.join(tmp, "record.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        return path

    def test_cli_valid_record_exits_0_without_granting_authorization(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp, _record())
            code, out, err = self._cli(
                ["check", "--record", path, "--now", "2026-12-18T21:00:00Z"])
        self.assertEqual(code, 0, err)
        self.assertIn("RECORD VALID", out)
        self.assertIn("NOT MASTER approval", out)
        self.assertIn("grants no authorization", out)

    def test_cli_invalid_record_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = _record()
            record["operator"] = "TBD"
            path = self._write(tmp, record)
            code, out, err = self._cli(
                ["check", "--record", path, "--now", "2026-12-18T21:00:00Z"])
        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err)
        self.assertIn("RECORD REJECTED", err)
        self.assertNotIn("RECORD VALID", out)

    def test_cli_plan_schema_and_session_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = _record()
            plan_path = os.path.join(tmp, "plan.json")
            with open(plan_path, "w", encoding="utf-8") as handle:
                json.dump(_plan(), handle)
            with open(plan_path, "rb") as handle:
                record["plan"]["sha256"] = hashlib.sha256(
                    handle.read()).hexdigest()
            record["plan"]["path"] = plan_path
            record_path = self._write(tmp, record)

            code, out, err = self._cli(
                ["check", "--record", record_path, "--plan", plan_path,
                 "--now", "2026-12-18T21:00:00Z"])
            self.assertEqual(code, 0, err)
            self.assertIn("RECORD VALID", out)

            mismatched = _plan()
            mismatched["session"]["operator"] = "someone-else"
            with open(plan_path, "w", encoding="utf-8") as handle:
                json.dump(mismatched, handle)
            code, _, err = self._cli(
                ["check", "--record", record_path, "--plan", plan_path,
                 "--now", "2026-12-18T21:00:00Z"])
            self.assertEqual(code, 1)
            self.assertIn("does not match the D-5 record", err)

            with open(plan_path, "w", encoding="utf-8") as handle:
                handle.write('{"session": {"operator": "a", "operator": "b"}}')
            code, _, err = self._cli(
                ["check", "--record", record_path, "--plan", plan_path])
            self.assertEqual(code, 1)
            self.assertIn("duplicate JSON key", err)

    def test_cli_missing_record_exits_1(self):
        code, _, err = self._cli(
            ["check", "--record", "definitely-not-here.json"])
        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err)


if __name__ == "__main__":
    unittest.main()
