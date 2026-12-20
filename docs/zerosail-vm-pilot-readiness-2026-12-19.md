# VM pilot readiness checklist (MEUNIERE live prep session)

Date: 2026-12-19

Status: OFFLINE PREPARATION ONLY. This checklist authorizes nothing: no pilot
session is approved, no VM was launched, no adb call, capture or account
operation was made to write it. It reuses the README, the live-command design
note, the item (B) design note and the D-2/D-6 records.

## 1. Which VM test this covers

A MEUNIERE live-prep pilot: the driver in `fixed-slot` mode on a disposable
Bliss clone, validating device gates, live frame capture, card-template
matching, tap delivery, the post-card poll and park behaviour.

It is NOT a capture, NOT a measured window and NOT the D-2 combined-instrument
validation. The driver is both a tap source and a screen capturer, so it must
be ABSENT from any tracefs / SurfaceFlinger-sampler window (README hard rule;
`docs/zerosail-d2-combined-validation-acceptance-2026-12-18.md`).

Testing coordination (current recommendation): Stage-A first, then D-2 after
its separate approval, then MEUNIERE in a separate prep window. This pilot is
last in that order and must not overlap either earlier session.

If the upcoming VM test is the D-2 combined validation instead, STOP: D-2 is
not authorized and is a separate decision chain
(`docs/zerosail-d2-combined-validation-acceptance-2026-12-18.md`,
`docs/zerosail-d6-offline-readiness-2026-12-18.md`). This checklist neither
covers nor enables it.

## 2. Exact commit and configuration to validate

- Commit: `4612a04aa101c8be7c248eb2b7b18169efa56ad5` - head of draft PR #20
  ("Fix configuration schema and validator consistency", base `main`
  `d3d4e28`). The PR delta is config schema/validation only (4 files,
  +133/-2) and changes no live path. This checklist adds documentation only.
  PR #20 is DRAFT and UNMERGED; validating it does not merge it.
- Config: derive it in the pilot work area from `config/example-fixed-slot.json`
  and do NOT commit it:
  - `consent.live_taps: true` and `consent.live_serial: "127.0.0.1:5556"`
    (both required for live);
  - `marker_confirm.enabled: false` (marker recognition unvalidated, section 6);
  - `results_dismiss.enabled: false` (template/coordinate unvalidated, section 6);
  - `np.enabled: false`, mode `fixed-slot` (np-aware is refused live);
  - otherwise defaults (`tap_delay_ms` 200, `pre_attack_settle_ms` 1000,
    `post_card_timeout_ms` 45000, `render_wait_ms` 800, `adb_timeout_ms`
    30000) unless the predeclaration records an explicit change;
  - record the config SHA-256 in the predeclaration before launch.
- Command: `python -m zerosail_driver.cli live --config <pilot.json>
  --i-understand-live --frames-out <dir> --max-steps <n>` with
  `--max-steps` predeclared (start at 1-2, never unbounded).
- Client: use the installed FGO client exactly as found; never update or
  modify it. Record versionName/versionCode. Standing pin history:
  2.141.1/506 was the template-provenance version; 2.142.0/507 was the
  installed JP version in the 2026-12-18/19 sessions. If the installed
  version differs from the predeclared expectation: STOP.

## 3. Offline checks already completed (2026-12-19)

- Full offline suite in the pinned venv
  (`%TEMP%\zerosail-driver-venv`):
  **175 tests OK (2 skipped)** at `4612a04`.
- `config-validate` on both examples: `example-fixed-slot.json` OK,
  `example-np-aware.json` OK (exit 0 each).
- `cli selftest`: exit 0.
- Draft PR #20 open with the schema/validator consistency fix.
- Merge-readiness map (report 2026-12-16, external): gate A closed; C, D, E, F
  closed; B and G open; H tied to B; I, K, L documented limitations; J refused
  by design.

Remaining gaps - all live-only; no offline test can close them: live frame
cadence; template matching on live screencaps; tap delivery and timing on the
guest; whether the post-card poll can reach a strict ATTACK_READY on a real
guest; `render_wait_ms` / settle / timeout suitability; dialogs, loading and
turn transitions; exact adb device strings. Full list:
`docs/zerosail-live-command-2026-12-16.md` section "What remains unvalidated".

## 4. Required operator consent and prerequisites

- Explicit user authorization for THIS exact session (none exists now), plus
  sole operator, quiet host, and one VM/emulator at a time host-wide (QEMU and
  LDPlayer count together).
- Fresh disposable child overlay over the read-only base recorded in the D1
  JSON (`d2_d1_canonical_launch.json`): currently
  `E:\zero-sail\images\bliss-data-preseeded-2.142.0-20261218.qcow2`,
  8,595,570,688 B, SHA-256 `dc3a7097dd0bdd26a7ec04f14c3d988fb4e1f1327003a5dc20f5dcd0ee277b1a`,
  status `B1_OPTION_A_PRESEEDED_READ_ONLY_BASE_PENDING_MASTER_D1_APPROVAL` - do
  not boot it for a pilot until D1 is approved. Never boot a base directly.
  Preserve the original base (`bliss-data-userclone.qcow2`, `b7f7ebcd...41c5`),
  the source smoke overlay (`4862f388...bc68`) and the baseline
  (`47478ED3...2461`); record every parent hash before launch and verify it
  unchanged after, with VM-down renames only (never wipe).
- Pinned adb `E:\digitalis\part2\sdk\platform-tools\adb.exe`; explicit
  `adb connect 127.0.0.1:5556`; stale LAN serial disconnected host-side;
  `adb devices` shows exactly one device, `127.0.0.1:5556` in state
  `device`.
- Gates F1-F4 (as in prior prep sessions): fingerprint/kernel readback;
  exactly one adb device; `wm size` 1024x768 and the 144.06984 Hz mode in
  `dumpsys display`; `pm path` non-empty with the version recorded.
- Predeclaration frozen BEFORE launch: config hash, `--max-steps`, settle and
  poll values, stop rules, expected client version, AP budget.
- Tool hash freeze: `python tools/d6_manifest.py generate` / `verify` over the
  driver files and config (offline; grants no authorization).
- Every tap logged with time, coordinates, button and resulting screen;
  screenshots preserved.
- Park-don't-scrap; no credentials, SQ, purchases or refills; no client change.

## 5. Expected stop conditions and evidence to record

Stop and park (never retry blind, never tune mid-session):

- Any identity/display/version/adb gate mismatch: STOP before driving.
- Consent refusal (missing flag or config gate): exit 2, zero taps.
- Unrecognised screen: PARK with frame hash and zero taps.
- Not strictly ATTACK_READY within `post_card_timeout_ms`: cards are sent
  once and Attack is NOT tapped. The chain-bonus results display is the known
  case (item B): park.
- Rogue coordinate or non-Attack final tap: park with zero taps.
- WaveError: parked, exit 0, zero taps.
- Transport failure after the card taps began or during the post-card poll:
  parked, exit 0, with the attempted taps recorded; a timed-out tap has an
  unknown outcome, which the park reason states.
- Unexpected dialog or unknown state: USER INTERVENTION REQUIRED with
  screencap and resume point.

Exit codes (verified against `zerosail_driver/cli.py` and `live.py`):

- **0 = clean stop**: `--max-steps` reached, policy completion (no taps), OR
  a PARK. A parked session returns 0, so the exit code alone never means
  "safe to continue".
- **1 = an uncaught error escaped the run**: for example the adb
  connect/device check failed (missing, extra or offline serial), a screencap
  at the start of a step failed, a dismissal tap failed, replay frames ran
  out, or a detection error. No summary JSON is printed; read stderr.
- **2 = refused before driving or bad arguments**: invalid config, missing
  consent flag or config gate, np-aware live, `--max-steps` < 1, or a
  transport/detector construction refusal.
- Caution: a WaveError, or a transport failure mid-sequence or in the poll,
  does NOT return 1 - it parks and returns 0.

After every run, before acting, inspect: the summary's `result.parked`,
`park_reason`, `park_step`, `park_frame_sha256`, `result.taps` and
`result.states`; the per-step audit JSONL action (including the taps
attempted for a parked sequence); and the saved frames. A parked run is a
decision point for the operator, not a pass.

Evidence to record:

- Predeclaration, pilot config and hashes; as-run QEMU command line; F1-F4
  gate readbacks.
- `tap-log.tsv` with per-tap screenshots and hashes; the `--frames-out`
  directory with `audit.jsonl`, driver stdout/stderr and exit code.
- STOP file timestamp; QEMU exit code; VM count 0; `adb devices` empty at
  closeout.
- Disk hashes: every read-only parent (baseline, userclone, source smoke
  overlay, D1 base) verified unchanged; used clone preserved.
- AP spent, SQ, refills, apples, purchases accounting.
- `manifest.csv` of the evidence directory.

## 6. Outstanding limitations

- **Item B (turn boundary) is PARKED** by user decision (2026-12-16; three
  failed attempts). Do not edit the driver for it, do not retry coordinates
  and do not tune thresholds unless the user explicitly asks again. The
  polling/Attack-bridge and optional results-dismiss machinery exists offline
  but does not close B (`docs\zerosail-meuniere-item-b-design-2026-12-16.md`).
- **Marker recognition is UNVALIDATED**: `marker_confirm` has no validated
  visual marker source; the real two-badge frame can never complete. Keep it
  off in the pilot.
- `results_dismiss` template and coordinate are UNVALIDATED (the candidate
  scored 0.73-0.78 on the prior failure frames; recorded center taps did not
  clear the display). Keep it disabled.
- NP-charged detection is uncalibrated (`charge_threshold` 55.0 vs an
  uncharged gauge reading up to 54.94): np-aware is refused live.
- `render_wait_ms` 800, `pre_attack_settle_ms` 1000 and
  `post_card_timeout_ms` 45000 are starting values from limited observation,
  not validated guarantees.
- Card identity can be imprecise (one recorded sequence read Arts/Arts/Arts
  where the game showed a Brave Chain with a Buster), and card-draw
  determinism was not visually audited.
- On a guest, command-phase frames have been classified UNKNOWN (attack button
  present but card colours partially matched; ATTACK_READY requires attack
  present and 0/5 card colours). The pilot must measure whether the post-card
  poll can ever confirm.
- D-2 still gates any capture: six pre-conditions (both instruments in one
  window; global clock and no event loss; usable sampler timestamps; a
  RELIABLE clock mapping, not an assumed one; correct FGO layer attribution;
  no material perturbation). A pilot does not advance D-2, which is not
  authorized.
- No performance/FPS/stable-30/gauge/A-vs-B claim follows from a pilot.
  Gauge unchanged: confidence 10% (6-25), score 45/100, [P1] 60.2 ms,
  target <=33.3 ms.

## 7. Readiness verdict

- **Ready for an explicitly authorized prep-session pilot: YES, with
  conditions** - fixed-slot only, marker/dismiss/NP disabled, disposable
  clone, all gates, frozen predeclaration, no capture overlap.
- **Not ready for**: a measured capture, closing item B, validating marker or
  NP recognition, or merging PR #20 (draft, unmerged).

## 8. References (reuse, do not duplicate)

- `README.md` - Usage (live consent), Config table, Next step conditions.
- `docs\zerosail-live-command-2026-12-16.md` - design and unvalidated list.
- `docs\zerosail-meuniere-item-b-design-2026-12-16.md` - item B.
- `docs\zerosail-d2-combined-validation-acceptance-2026-12-18.md` - D-2 gates.
- `docs\zerosail-d6-offline-readiness-2026-12-18.md` - D-6 freeze gaps.
- `docs\zerosail-capture-labeling-protocol-2026-12-17.md` - capture labels.
