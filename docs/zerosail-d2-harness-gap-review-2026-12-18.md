# D-2 harness gap review (driver-side checklist vs d2_harness)

Date: 2026-12-18

Status: offline review only. The harness was read and its tests were run;
it was not modified. No VM, ADB, game, capture, push or merge was performed.
D-2 execution and the 70 s capture remain unauthorized.

## 1. Sources

- Checklist under review: `docs/zerosail-d2-combined-validation-acceptance-2026-12-18.md`
  (this repository).
- Harness: `d2_harness.py` (schema `d2-harness/2`), `d2_combined_runner.py`,
  `d2_paired_markers.py`, `d2_execution_state_machine.py` and the
  `test_d2_*.py` offline tests (117 tests, all passing).
- Program documents by filename: `zerosail-d2-combined-validation-prereg-2026-12-17.md`,
  `zerosail-d2-master-decision-sheet-2026-12-18.md`,
  `zerosail-d2-stage-a-readiness-authorization-2026-12-18.md`,
  `zerosail-d2-blocker-resolution-proposal-2026-12-17.md`,
  `zerosail-d2-decision-memo-2026-12-17.md`.

## 2. Gate map (G0-G7)

| Gate | Harness validator | Main evidence inputs | Synthetic coverage |
|---|---|---|---|
| G0 | `check_identity` | `manifest.json` identity: fingerprint, kernel, FGO version/versionCode, display, Hz, binary SHA-256, cmdline class; cfg approved references | exact-match and mismatch, reference required, strict boolean/number forms |
| G1 | `check_both_ran` | `tracefs.stats.json` (markers, events_total, window_seconds), `sampler_summary.json` (row_count, monotonic), `sampler_rows.csv`, `window.json` active seconds, `clock_mapping.json` markers/domain/offset/residuals | row-count and empty-row cases, rows outside window, metadata contradictions, marker-span mismatch, residual metadata mismatch, domain-field rules |
| G2 | `check_tracefs` | clock readbacks, malformed, per-CPU loss/entries/ring bytes, buffer bytes, window seconds, events_total | loss, missing fields, zero ring with events, huge integers, bad CPU key |
| G3 | `check_sampler` | `sampler_summary.json` layer flag, row count, monotonic flag, poll gaps, parse errors + CSV | gap bounds, median band, missing fields, metadata contradictions |
| G4 | `check_clock_mapping` | `clock_mapping.json` method/domain flags, clock names, 2+ markers with tracefs/guest/host ns, transform, residuals, max skew, same-machine flag | missing method/domain, one marker, bad shape, same-machine, residual over bound |
| G5 | `check_attribution` | `layer_attribution.json` verbatim layer name, package, PID match, active layer, rows restricted | wrong PID, inactive, unrestricted rows, empty name, missing package |
| G6 | `check_perturbation` | per-CPU loss, `host_summary.json` max host CPU, baseline flags, both gap distributions, poll gap | host threshold unresolved, missing baseline, metric mismatch |
| G7 | `check_window` | `window.json` battle flags, markers flag, active seconds vs cap | not battle, over cap, invalid seconds |

## 3. Confirmed gaps (all resolved 2026-12-18)

Method: the synthetic good case was evaluated with explicit thresholds
(5 ms clock, 400 ms poll, 80% host CPU, synthetic identity references), then
one field was mutated. The unmodified case was overall PASS. Each mutated case
below also evaluated as overall PASS BEFORE the fix; the recorded probes
describe that pre-fix behaviour, and each now fails its gate.

### H-1 Per-CPU statistics can be truncated - RESOLVED 2026-12-18

- Probe (before): `per_cpu` reduced to CPU 0 only - overall PASS.
- Impact: loss on the removed CPUs would have been invisible.
- Applied rule: `tracefs.stats.json` must declare `cpus_online` (non-empty,
  unique non-negative integer ids); `per_cpu` keys must be canonical decimal
  ids with no duplicate after normalisation, and the key set must equal
  `cpus_online` exactly (missing and extra CPUs are named in the failure).
- Regression: a truncated CPU set, an extra CPU id and a missing
  `cpus_online` list each expect D2-G2 FAIL.

### H-2 `events_total` is not reconciled with per-CPU entries - RESOLVED 2026-12-18

- Probe (before): `events_total` set to 1 while the per-CPU `entries_read`
  values summed to thousands - overall PASS.
- Applied rule: `sum(entries_read) == events_total` and
  `sum(entries_written) == events_total` on D2-G2.
- Fixture update: the synthetic good case now carries per-CPU entries
  `[117269, 117269, 117269, 117268]` (sum 469075 == `events_total`); the
  generated `fixtures/` and `selfcheck.json` were regenerated.
- Regression: an incremented `events_total` expects D2-G2 FAIL.

### H-3 The approved 128 MiB/CPU buffer size is not enforced - RESOLVED 2026-12-18

- Probe (before): `buffer_bytes_per_cpu` set to 16 MiB with a low ring rate -
  the headroom rule alone still passed - overall PASS.
- Applied rule: `buffer_bytes_per_cpu` must equal `134217728`
  (`APPROVED_BUFFER_BYTES_PER_CPU`), independent of the headroom ratio.
- Regression: 16 MiB/CPU expects D2-G2 FAIL.

## 4. Limitations (schema-level, not defects)

- `poll_gaps_ms` is summary-only: the harness checks `max_poll_gap_ms` equals
  its maximum and applies the median/consecutive rules, but no raw poll
  timestamps exist to recompute the list.
- G5 has no numeric PID or window-focus field; the three booleans are
  self-asserted. The checklist requires PID/focus evidence, which the harness
  cannot see.
- G6 host load is a single maximum scalar; "sustained" saturation cannot be
  judged from it, and both gap distributions are summaries without raw rows.
- G4 clock-domain names are free strings; there is no semantic cross-check
  between `sf_timestamp_domain` and `sampler_row_domain_field` (the
  paired-markers module carries the convention, `d2_harness.py` does not).
- Marker presence is a boolean plus mapping metadata; the harness does not
  read the raw trace marker lines.
- Duplicate JSON keys collapse at parse time (the last occurrence wins), so a
  hand-edited `tracefs.stats.json` with a repeated `per_cpu` or `cpus_online`
  key cannot be detected after `json.loads`; the exact-CPU-id rule applies to
  the parsed document.

## 5. Status

All three confirmed gaps are resolved in `d2_harness.py` and
`test_d2_harness.py` (2026-12-18): H-1, then H-2, then H-3 as recommended.
Each fix is one validation branch plus synthetic regression tests; none
required a new threshold. No further harness change is recommended from this
review.

## 6. Verification

- Harness offline tests: **117 tests, OK** (114 before; 3 regression tests
  added).
- MEUNIERE offline suite: 145 tests, OK (unaffected by the harness edits).
- Harness files (SHA-256): `d2_harness.py`
  `C80F8E676DD49BE32D1D01253F908A288DFB27B77D43761C79020F8E473DA61C`,
  `test_d2_harness.py`
  `8D1C7C45261A951221C699950870891589A5B6DEF90A77BCDEAB8A79E3B70E10`,
  `selfcheck.json`
  `1636AE811CF9D4AF860B533851312F2ED83F27C043E40EF4AAB31827F3A9CC65`.
- `git diff --check`: clean.
