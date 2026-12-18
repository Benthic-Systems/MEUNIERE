# D-2 combined-instrument acceptance checklist (driver side)

Date: 2026-12-18

Status: documentation only, uncommitted draft. Aligned with the MASTER-approved
D-2 paper decisions (2026-12-18). D-2 has NOT been run and is NOT AUTHORIZED;
the 70 s capture remains NOT AUTHORIZED. No VM, emulator, adb, game client or
capture was used to write this.

## 1. Scope and authority

D-2 is the non-counted validation that direct tracefs and the 240 ms
SurfaceFlinger latency-ring sampler can run TOGETHER in one short battle window
with reliable clock mapping, correct layer attribution and no material
perturbation. It is a validation gate only, not a performance measurement.

The authoritative definition is the program record. Program documents, by
filename (the prereg defines the gates; the master sheet and the stage-a
record carry the later MASTER decisions):

- `zerosail-d2-combined-validation-prereg-2026-12-17.md` (D2-G0..G7 gate
  table and thresholds)
- `zerosail-d2-master-decision-sheet-2026-12-18.md`
- `zerosail-d2-stage-a-readiness-authorization-2026-12-18.md` (marker
  mechanism, conditions and limitations)
- `zerosail-d2-blocker-resolution-proposal-2026-12-17.md`
- `zerosail-d2-decision-memo-2026-12-17.md`

This document does not restate their rationale or re-decide anything. It is the
evidence checklist a future authorized session must fill in, plus the
clock-mapping detail that the record leaves to capture-mechanism approval.

Related documents in this repository: the README hard rule, the hybrid-driver
note and the capture-labeling protocol (naming and labeling conventions). Paper
approval is not session authorization.

## 2. Approved values quoted from the program record

Quoted, not re-derived. They are frozen; this document adds no thresholds.

- Window: TARGET 10-15 s of actual battle animation. The HARD GATE (G7) is
  that actual active duration is recorded, > 0 and within the 15 s cap;
  a run below 10 s is reported as below target, never padded.
- Tracefs: 128 MiB/CPU; 0 overrun / commit_overrun / dropped on every CPU;
  entries-written == entries-read; ring-bytes headroom >= 2x when projected
  to 70 s, applied PER CPU: for each CPU,
  `projected_70s = bytes_per_sec * 70`, `headroom = buffer_bytes / projected_70s >= 2.0`
  (the busiest CPU is the binding case, and every CPU must satisfy it).
- Sampler: 240 ms target poll; median interval 200-280 ms; maximum poll gap
  <= 400 ms; no two consecutive gaps > 400 ms; 0 parse errors; monotonic
  timestamps.
- Host: CPU/load recorded before, during and after; no sustained
  system-wide saturation above 80%; missing host-load evidence is FAIL.
- Clock: maximum residual PASS <= 5.0 ms; FAIL > 10.0 ms; 5.0-10.0 ms is FAIL
  unless MASTER gives an explicit waiver; preferred <= 1.0 ms.
- Same-window alignment: sampler rows inside the marker interval; tracefs
  `window_seconds` and reported `actual_active_seconds` agree within the
  predeclared 1.0 s tolerance.
- Same-boot idle baseline slice required; baseline and battle frame-gap
  distributions recorded with the same metric.

## 3. Common rules

- One VM boot, one operator, host quiet window recorded.
- Both configurations frozen and hashed BEFORE the run. No threshold, event
  or method change after data exists.
- Identity/display gates run before any capture; a mismatch means STOP.
- The layer name is derived mechanically for THIS boot and never reused.
- Raw outputs are preserved; every summary number is recomputable from raw
  files.
- Missing evidence is FAIL, never "unknown pass".
- A FAIL stops the sequence; evidence is preserved; no relabeling.

## 4. Gate-by-gate acceptance and evidence

For each gate: the approved condition, the evidence checklist that proves it,
and the FAIL conditions.

### D2-G0 Identity / display

Approved: guest identity matches the MASTER-approved references (fingerprint,
kernel, FGO version/versionCode, binary SHA-256 and `cmdline_class`), with
1024x768 and the expected 144.06984 Hz mode present.

Evidence: `sys.boot_completed=1`; fingerprint; kernel; `wm size`;
`dumpsys display` Hz; `pm path` and version fields; binary hash and the as-run
cmdline; each compared against the approved reference values.

FAIL: any mismatch, or a reference that is a placeholder rather than an
approved value.

### D2-G1 Both instruments ran in the same window

Approved: tracefs captured events and the sampler produced frame rows for the
same named window; sampler rows fall inside the marker-bounded interval;
tracefs `window_seconds` agrees with reported `actual_active_seconds` within
1.0 s.

Evidence: WINDOW_START/WINDOW_END marker timestamps (tracefs and operator
notes); the sampler row union; an alignment artifact showing the interval
containment and the seconds comparison.

FAIL: no overlap, rows outside the interval, or a tolerance breach.

### D2-G2 Tracefs integrity

Approved: `global` clock readback before and after; malformed field present
(missing => FAIL), 0 malformed or all explained; 0 overrun / commit_overrun /
dropped on every CPU; entries-written == entries-read. Approved event set:
`sched/sched_switch`, `sched/sched_wakeup`, `sched/sched_waking`,
`sched/sched_stat_wait` (optional but preferred),
`dma_fence/dma_fence_wait_start`, `dma_fence/dma_fence_wait_end`,
`dma_fence/dma_fence_signaled` (optional) - no silent additions or omissions.

Evidence: stats before/after; per-CPU stats; parser summary with the malformed
count and any explanation; clock readbacks; configured buffer size and the
headroom arithmetic above. Ring bytes are the only buffer-fit basis; rendered
text is not.

FAIL: any loss, any missing field, any unreconciled count, or a non-global
clock.

### D2-G3 Sampler integrity

Approved: FGO layer mechanically identified; no unexplained 0-row snapshot;
monotonic timestamps; no missing-poll gap beyond the 400 ms bound;
`parse_errors` field present (missing => FAIL) and 0.

Evidence: layer list and selected verbatim name; per-poll raw latency rows;
poll timestamps and the gap table; parse summary.

FAIL: any of the above.

### D2-G4 Clock mapping

Approved method: identify the domains from evidence, capture at least two
both-domain sync markers, compute the START-anchored offset, report the END
residual, and record the transform artifact. The marker mechanism is the
proposed guest-clock helper (conditionally approved); host brackets are
recorded separately. Section 5 below gives the detail.

Evidence: domain identification notes; raw marker timestamps in every domain;
transform formula; per-marker residuals; maximum residual; verdict.

FAIL: no both-domain marker evidence, mapping inferred only from "same
machine", no transform or residual recorded, or a residual above the bound
without an explicit waiver.

### D2-G5 Layer attribution

Approved: the sampled layer is positively attributed to FGO for the captured
window - verbatim name per boot, package/PID match, the active frame-producing
SurfaceView/BLAST layer (not StatusBar, launcher or navigation), rows only from
that exact layer.

Evidence: `dumpsys SurfaceFlinger --list` raw output; the selected line; FGO
PID (`pidof com.aniplex.fategrandorder`); window focus evidence
(`mCurrentFocus`/window dump); positive active-surface attribution - the
selected layer's own `--latency` rows grow during the window AND the
PID/window-focus evidence ties that exact layer to the FGO process (no
inference is drawn from other layers' behaviour); the sampler's row source.

FAIL: package-name-only match without layer identity, an ambiguous layer, or
rows from another layer.

### D2-G6 No material perturbation

Approved: the bounds in section 2, a required same-boot idle baseline slice
(layer present, no animation target), and baseline-vs-battle frame-gap
distributions recorded with the same metric. D-2 acceptance is "no
pathological perturbation/loss signature", not performance improvement or
regression; a "felt smooth" observation is not evidence.

Evidence: host CPU/load snapshots before/during/after; poll timing; tracefs
loss counters; sampler gaps; baseline slice summary (same boot, layer present,
no animation target); both gap distributions; an explicit statement that this
is a perturbation check, not performance. A PASS is not allowed on baseline
presence alone: both distributions must be recorded and the comparison stated.
No numeric frame-gap-inflation bound is approved.

FAIL: missing host-load evidence, sustained > 80% saturation, any trace loss,
a poll-gap breach, or a baseline slice that is absent or not from the same
boot.

### D2-G7 Workload / window validity

Approved: the window contains FGO battle animation (not menu, loading or
transition only); actual active duration recorded (> 0, and reported against
the 15 s cap); markers bound the analyzed interval; the same-window alignment
rule of G1 holds. The 10-15 s figure is the TARGET; the gate is the recorded
actual duration, not a 10 s minimum.

Evidence: pre/start/end/post screenshots or equivalent state proof; marker log;
duration computation; the approved workload reference.

FAIL: non-battle content, missing markers, or duration outside the rule.

## 5. Clock mapping detail

The method (START-anchored offset, END residual), the thresholds and the
skew bound are approved on paper. The proposed guest-clock marker mechanism is
CONDITIONALLY APPROVED, with the conditions below; the exact live capture
procedure and tool freeze are NOT approved (D6), and the guest helper has never
been executed on a guest.

Domains, each identified from evidence and recorded:

- tracefs main instance: `global` readback before and after.
- SurfaceFlinger `--latency` frame timestamps: domain identified from source
  evidence for this guest build; never assumed equal to tracefs `global`.
- guest-clock marker instance: `mono` (CLOCK_MONOTONIC) or `boot`
  (CLOCK_BOOTTIME) only, SELECTED by that G4 source evidence - not assumed.
- sampler/host poll timestamps: the clock used by the sampler script, named.

Proposed marker mechanism (as recorded in
`zerosail-d2-stage-a-readiness-authorization-2026-12-18.md`):

- A marker-only auxiliary tracefs instance runs on the selected guest clock
  beside the main `global` instance.
- At each boundary (WINDOW_START, WINDOW_END) the helper writes
  `D2-MARKER <NAME>` to the guest-clock instance `trace_marker` FIRST and the
  global instance `trace_marker` SECOND.
- The host records a host monotonic nanosecond bracket around the helper adb
  invocation (`host_ns_before`, `host_ns_after`; `host_ns` is their integer
  midpoint). Host brackets are recorded SEPARATELY: the 5 ms residual gate
  applies to the tracefs<->guest/SF mapping, not to host-clock
  synchronization, and bracket width is recorded but currently
  unbounded/unverified by the gate.
- The host pulls the marker lines from both instances, extracts exactly one
  integer-ns timestamp per marker text (missing or duplicate fails closed),
  and assembles `tracefs_ns`, `guest_ns`, `host_ns`, the clock names and the
  bracket fields.

Transform (START-anchored, END residual):

- `offset_start_ns = tracefs_ns(WINDOW_START) - guest_ns(WINDOW_START)`
- `predicted_tracefs_end_ns = guest_ns(WINDOW_END) + offset_start_ns`
- `end_residual_ns = tracefs_ns(WINDOW_END) - predicted_tracefs_end_ns`
- Bound: PASS <= 5.0 ms; 5.0-10.0 ms FAIL unless an explicit resolved MASTER
  waiver reference exists; > 10.0 ms FAIL regardless; preferred <= 1.0 ms.

Artifact fields: domain identifiers and how each was identified; raw marker
timestamps; transform; per-marker residuals; maximum residual; host brackets
and widths; verdict.

Recorded limitations (approval conditions, retained in substance from the
program record):

1. Clock-domain limit: only `mono` and `boot` guest clocks are supported; the
   SF domain must be selected by evidence and must match. Other domains need
   a re-approved extension.
2. Host transport uncertainty: the ADB bracket carries transport latency, is
   recorded, and is not bounded by the gate; it is not a 5 ms host-clock
   claim.
3. Sequential-write bias: the guest-domain marker is written first and the
   global marker second, so the START-anchored offset includes the inter-write
   gap. The END residual tests drift/stability, NOT the constant write-order
   bias. No reverse-order or same-boundary control exists; D6 would have to
   add one if absolute mapping accuracy is required.
4. Untested helper: the helper is static text and has never run; root access,
   instance creation, per-instance clock setup, `trace_marker` permissions and
   cleanup are unvalidated pending D6.

Further method limits: the residual proves consistency at the markers, not
correctness between them; the sampler timestamps have frame granularity; domain
identification is build-specific; the transform does not validate tracefs
against an external clock; a guest suspend would change the offset, so "no
suspend" is an assumption to record, not rely on silently.

## 6. atrace input probe / explicit waiver

The D-2 definition includes `atrace input`, but the Perfetto ftrace producer is
dead on this Bliss guest, so atrace must never be routed through it. The
approved paper procedure:

1. Preflight viability probe only, on the tracefs/atrace path:
   `atrace --list_categories` and `atrace --async_start input` availability;
   stop immediately after the probe.
2. If viable: include the atrace input markers in D-2 and record the commands
   and output.
3. If not viable: MASTER gives an explicit waiver/replacement with the
   rationale recorded. It is never silently dropped.

D-2 stays blocked until the probe result is recorded and the include/waive
decision is applied. Evidence: the command transcript, its output and the
decision record.

## 7. Verdict and record format

- PASS only if D2-G0..G7 all pass with recorded evidence. PASS validates the
  combined instrument for DESIGNING a 70 s capture proposal only: no 70 s
  authorization, no A-vs-B settlement, no gauge or performance claim.
- FAIL if any gate fails or any evidence is missing; the specific failure is
  reported and the evidence preserved.
- The record is a table: gate, PASS/FAIL, one-line reason, and the SHA-256 of
  each evidence artifact.

## 8. Approved paper decisions vs outstanding execution approvals

| Item | State |
|---|---|
| Thresholds and methods (clock 5/10 ms and preferred 1 ms, poll 240/200-280/400 ms, host 80%, 128 MiB/CPU and 2x 70 s headroom, zero loss, baseline slice, atrace probe/waiver procedure, layer attribution fields, post-D-2 meaning) | APPROVED ON PAPER 2026-12-18 |
| G0 binary SHA-256 and `cmdline_class` reference values | UNRESOLVED - MASTER approval required |
| Exact both-domain sync-marker capture mechanism | Mechanism CONDITIONALLY APPROVED (four recorded limitations); exact live procedure / tool freeze NOT approved (D6) |
| Exact workload, party/loadout, AP budget, operator | UNRESOLVED - MASTER approval required |
| atrace include or waiver | Pending the guest probe |
| Live runner / tool freeze | NOT APPROVED (no live executor is frozen) |
| D-2 session authorization | NOT GRANTED - no standing authorization exists |
| Guest-only evidence (G1 identity readbacks, probe, layer/PID/focus, clock-domain provenance, workload readiness, the combined run itself) | NOT COLLECTED |

## 9. Non-claims

This document changes no driver behavior, authorizes no run, and moves
nothing: no performance, FPS, stable-30, gauge, A-vs-B or counted verdict is
claimed or changed.
