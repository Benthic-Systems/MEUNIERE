# D-6 offline readiness: live D-2 procedure and tool freeze

Date: 2026-12-18

Status: OFFLINE PROPOSAL ONLY. D-6 is NOT approved or frozen. D-2 is NOT
authorized and the 70 s capture is NOT authorized. Stage-A is neither
executed nor affected. No VM, ADB, game, capture, disk conversion, push or
merge was used to write this.

## 1. Scope and authority

D-6 is the MASTER decision that freezes the live D-2 procedure and tools
before a D-2 launch: paired-marker guest setup/teardown, runner, hash-freeze
and helper validation. A D-2 launch requires the D-6 freeze first. Today no
live capture executor exists or is frozen, and plan-only output is not
authorization.

Stage-A is a SEPARATE authorization with its own narrow session scope
(menu-only G1/G2/G5 guest checks). It is not D-2, it does not require D-6,
and nothing here changes its state; D-2 consumes its recorded results. The
Stage-A authorization remains WITHHELD per the program record, and this
document assumes nothing about it.

Program documents, by filename (authoritative; read in this order):

- `zerosail-d2-combined-validation-prereg-2026-12-17.md` (D2-G0..G7 and the
  run definition)
- `zerosail-d2-master-decision-sheet-2026-12-18.md` (D1-D6 decisions)
- `zerosail-d2-stage-a-readiness-authorization-2026-12-18.md` (marker
  mechanism, conditions, Stage-A boundaries)
- `zerosail-d2-blocker-resolution-proposal-2026-12-17.md`
- `zerosail-d2-decision-memo-2026-12-17.md`

This document adds only the offline readiness view for D-6: the proposed
sequence, prerequisites, evidence outputs, stop/cleanup rules, and the gap
between each step and existing tooling. Gate text is not repeated here; see
`docs/zerosail-d2-combined-validation-acceptance-2026-12-18.md`. No live
executor is built or proposed as code here.

## 2. Existing tooling inventory

All files are in `d2_harness/` unless noted. "Offline" means no guest
contact; none of these has ever driven a VM.

| Component | File | What it does | Live role at D-6 | Status |
|---|---|---|---|---|
| Plan validator | `d2_combined_runner.py` | Validates caller-supplied predeclared inputs and renders the ordered plan, stop rules and evidence package; exit 0 = `PLAN_ONLY_NOT_AUTHORIZATION` | Defines the ordered procedure | EXISTS (offline); does not verify MASTER approval |
| Evaluator | `d2_harness.py` | D2-G0..G7 checks over a case directory | Offline evaluation of the collected case | EXISTS; 117-test suite |
| Paired markers | `d2_paired_markers.py` | Marker schema, tracefs text parser, START-anchored offset with END residual, 5/10 ms thresholds | Computes the clock-mapping artifact | EXISTS (offline); the exact capture mechanism is NOT approved |
| Guest marker helper | `d2_guest_markers.sh` | Writes `D2-MARKER <NAME>` to the guest-clock instance first, the global instance second | Marker emission inside the guest | EXISTS as text only; NEVER executed |
| Execution simulator | `d2_execution_state_machine.py` | Models the whole sequence with `FakeD2Operations` only | Procedure definition and test oracle | EXISTS; simulation-only by construction |
| D1 launch reference | `d2_d1_canonical_launch.json` | Binary/guest-image hashes, canonical argv class, prelaunch and as-run guards | Launch identity and argv guard | PROPOSAL; D1 and B1 pending |
| Offline tests | `test_d2_*.py` | 117 tests | None | EXISTS, all passing |

Reusable as is: the evaluator, the plan validator, the marker math and the
simulator (as a specification and oracle). None of them touches a guest.

## 3. Proposed execution sequence and tooling map

The sequence follows the plan renderer's `steps`, the prereg, and the
simulator's state order. Status: EXISTS / PARTIAL / MISSING for the LIVE
implementation, not for the offline model.

### S1. Freeze inputs and tool hashes

- Action: hash the harness files, the plan config and the rendered plan;
  record versions before anything runs.
- Tooling: `d2_combined_runner.build_plan` plus manual hashing.
- Status: PARTIAL. No tool-hash manifest format, no freeze record and no
  run-time check that the tools match the frozen hashes.

### S2. Authorization record check

- Action: confirm the explicit MASTER D-5 authorization names the
  operator/session, base disk, workload, AP budget, prereg version and
  quiet-window rules.
- Tooling: none. The runner echoes `authorization_reference` and states it
  does not verify MASTER approval; the simulator's `check_authorization` is
  fake-only.
- Status: MISSING an authorization artifact schema and checker.

### S3. Host/VM prerequisites and launch

- Action: quiet host, one VM, one operator; launch with the approved binary
  and canonical argv class (audio args, loopback adb, stdio QMP, disposable
  overlay over a read-only base); capture the as-run command line before adb.
- Tooling: `d2_d1_canonical_launch.json` (prelaunch assertions, as-run
  guard).
- Status: PARTIAL. The JSON is proposal text pending D1 and B1; no launcher
  exists; the as-run `Win32_Process.CommandLine` capture is specified but
  not implemented.

### S4. Identity and display readbacks (D2-G0)

- Action: fingerprint, kernel, FGO version/versionCode, 1024x768, 144 Hz
  mode, boot completed.
- Tooling: `d2_harness.check_identity` (evaluation side only).
- Status: PARTIAL. No collector produces `manifest.json` from the guest.
  The Stage-A G1 readbacks are a prerequisite input; D2-G0 is re-verified
  in the D-2 session.

### S5. D4 include/waiver decision record

- Action: consume the Stage-A G2 `atrace input` viability probe result
  (tracefs/atrace path only, never the dead Perfetto producer) and record
  MASTER's include or explicit waiver decision, with rationale, for D-2.
- Tooling: none (a decision record only).
- Status: MISSING the decision record. The probe itself is a Stage-A
  prerequisite, not a D-2 step (see section 4).

### S6. Layer attribution (D2-G5)

- Action: `dumpsys SurfaceFlinger --list`, `pidof`, window focus, active
  frame-producing layer; derive the verbatim layer name for this boot.
- Tooling: `d2_harness.check_attribution` (evaluation side only).
- Status: PARTIAL. No derivation script produces `layer_attribution.json`.
  Stage-A G5 readbacks cover foreground/PID/window only, NOT layer
  attribution; D2-G5 requires the separate active-layer proof (the selected
  layer's own rows plus PID/focus/surface evidence) during D-2.

### S7. Clock-domain evidence, tracefs instances and paired markers (D2-G4)

- Action: create the main `global` instance and the marker-only guest-clock
  instance; capture the SF `--latency` domain source evidence; at each
  boundary run the helper with a host bracket and pull both marker lines.
- Tooling: `d2_paired_markers.py`, `d2_guest_markers.sh`.
- Status: PARTIAL. The mechanism is conditionally approved with four
  recorded limitations (domain limit, host bracket, sequential-write bias,
  untested helper); no host-side marker driver exists; the helper has never
  run; the domain source evidence for this build is not recorded.

### S8. Tracefs capture configuration

- Action: configure the instance on `global`, 128 MiB/CPU, the required and
  optional events, no `set_event_pid`.
- Tooling: described in the plan; the validated procedure lives in earlier
  capture records, not in code.
- Status: MISSING an executable, hashed setup script.

### S9. Baseline sampler slice (D2-G6)

- Action: same-boot idle slice with the layer present, no animation target;
  record the gap distribution with the same metric as the battle slice.
- Tooling: the sampler script is caller-supplied (not in the harness);
  `d2_frame_gap_compare.py` is an exploratory prototype.
- Status: PARTIAL. No sampler script ships and no baseline artifact
  producer exists.

### S10. Battle window combined capture

- Action: run both instruments in one marked 10-15 s battle-animation
  window with the driver absent.
- Tooling: the simulator models it (`capture_battle_window`); nothing real.
- Status: MISSING - this is the live executor the D-6 freeze would cover.

### S11. Evidence collection and manifest

- Action: assemble the case artifacts (`manifest.json`,
  `tracefs.stats.json`, `sampler_summary.json`, `sampler_rows.csv`,
  `clock_mapping.json`, `layer_attribution.json`, `host_summary.json`,
  `window.json`), raw files and their SHA-256 manifest.
- Tooling: `CASE_ARTIFACTS` in the runner; `d2_harness.evaluate` consumes it.
- Status: PARTIAL. The list and consumer exist; no collector or manifest
  generator exists.

### S12. Teardown and cleanup

- Action: the eight required cleanup actions - disable tracefs events,
  remove the instance, restore global settings, QMP clean shutdown, verify
  QEMU exit 0, adb disconnect, verify no guest processes, verify the base
  hash unchanged - plus explicit empty failures.
- Tooling: `REQUIRED_CLEANUP_ACTIONS` in the simulator only.
- Status: MISSING a live implementation; none of the eight has a scripted,
  validated path.

### S13. Offline evaluation

- Action: evaluate the collected case with the frozen thresholds.
- Tooling: `d2_harness.evaluate`.
- Status: EXISTS.

### S14. Verdict and report

- Action: per-gate PASS/FAIL table with evidence hashes and the D-2
  interpretation rule.
- Tooling: the harness report plus a short report by the operator.
- Status: PARTIAL (report format not frozen).

## 4. Prerequisites before a D-6 freeze

Stage-A lane (separate authorization, currently WITHHELD; not D-2, does not
require D-6):

0. Once Stage-A is authorized, its narrow G1/G2/G5 session with its own
   operator and quiet-window rules, and its recorded results: G1 identity
   and display readbacks, G2 the `atrace input` viability probe, G5 FGO
   foreground/PID/window readbacks in menu-only scope (no layer
   attribution). The D-2 plan consumes these results. It may not demand
   combined-run evidence from Stage-A, and Stage-A cannot produce it.

D-2 lane (after the Stage-A record exists):

1. D-1 references: approved binary SHA-256 and `cmdline_class`, and the
   B1-resolved base disk, with the final D1 JSON re-approved.
2. D-2: the exact paired-marker capture mechanism and helper conditions
   approved (the method is approved; the procedure is not).
3. D-3: an approved workload, party, AP budget and operator.
4. D-4: the Stage-A G2 probe result reviewed and the include or waiver
   decided.
5. D-5: an explicit session authorization - none exists.
6. D-2 guest-only evidence gathered in the authorized D-2 session, only
   after the D-6 freeze.
7. Host quiet window and sole VM/adb operator confirmed.

## 5. Evidence outputs

Stage-A evidence (input, produced under the separate Stage-A authorization
while it remains withheld from execution, never by D-2): G1 identity/display
readbacks, the G2 atrace probe command transcript and output, G5
foreground/PID/window readbacks, and the Stage-A session record. They feed
D4 and the D-2 prerequisites; they are not D2-G0..G7 evidence.

D-2 evidence (produced only in the authorized D-2 session, after the D-6
freeze; D2-G0..G7 cannot be required before it):

- Freeze record: tool hashes, plan config hash, plan JSON hash.
- Authorization record reference.
- Launch: as-run command line, binary and guest-image hashes, base hash
  before/after.
- Per gate: the artifacts in section S11, the raw tracefs per-CPU and merged
  buffers with stats before/after, the raw sampler TSVs, the marker log and
  the clock-mapping artifact with residuals and limits, the host load
  summary, and window screenshots pre/start/end/post.
- Cleanup log with all eight actions and failures.
- Verdict table with one SHA-256 per artifact.

## 6. Stop and cleanup rules

- Identity, display or FGO install gate fails: STOP, no capture.
- Tracefs clock not `global` before or after: STOP/FAIL.
- Layer not positively attributed to FGO: STOP.
- Any overrun, commit_overrun or dropped event, or a reconciliation
  mismatch: FAIL, preserve evidence, never relabel.
- Clock mapping missing, ambiguous or residual over bound: FAIL.
- Host noisy or VM interference: park and record.
- User intervention needed: park USER INTERVENTION REQUIRED with a
  screencap and resume point; no wipe.
- After ANY launch attempt or abort: run cleanup; cleanup failure is
  terminal and blocks evaluation.

## 7. Unresolved approvals

| ID | Item | State |
|---|---|---|
| D1 | G0 binary/cmdline references and final D1 JSON | UNRESOLVED |
| B1 | Base disk choice | PENDING (not final for Stage-A) |
| D2 | Exact both-domain marker capture mechanism | CONDITIONALLY APPROVED; procedure NOT approved |
| D3 | Exact workload/party/AP budget/operator | UNRESOLVED |
| D4 | atrace include or waiver | Pending the Stage-A G2 probe; decision recorded afterwards |
| D5 | Explicit D-2 session authorization | NOT GRANTED |
| D6 | Live procedure/tool freeze (this document's subject) | NOT APPROVED, NOT IMPLEMENTED |
| - | G0..G5 guest-only evidence | NOT COLLECTED |

## 8. Missing implementation, ranked

1. The live executor itself (D-6 object): no runner, no hash-freeze.
2. Authorization artifact schema and checker (D-5).
3. Guest setup/teardown scripts for the two tracefs instances and markers.
4. Host-side marker driver (brackets, marker pull, record assembly).
5. atrace viability probe tooling (Stage-A prerequisite feeding D-4, not a
   D-6 blocker).
6. Case collector and manifest generator.
7. Layer-attribution derivation script.
8. Sampler script distribution and baseline artifact producer.
9. Tool-hash freeze manifest and check.

The 117 offline tests cover the evaluator, plan validator, marker math and
simulator; none of them covers a live step, by design.

## 9. Boundaries

- Stage-A: unchanged; this document does not execute it and does not alter
  its authorization state, which remains WITHHELD. Stage-A requires separate
  authorization for the G1/G2/G5 session; its evidence is an input to D-2,
  not a substitute for D2-G0..G7, and D-2 combined-run evidence may not be
  required from it.
- D-2: not authorized; a D-6 freeze would not authorize it (D-5 is
  separate).
- 70 s capture: not authorized; D-2 PASS would only validate the instrument
  for designing a proposal.
- No live executor is built here; the simulator stays fake-only.

## 10. Verification

- Harness offline tests: 117 tests, OK.
- MEUNIERE offline suite: 145 tests, OK.
- `git diff --check`: clean.
