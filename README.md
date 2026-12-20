# MEUNIERE

A small, deliberately non-adaptive driver that combines an FGA-style
authored policy (a text config that says what to tap) with FGO-py-style
host-side detection (OpenCV template matching over adb screenshots).

<a name="status-and-honest-limits"></a>

## Status

- Live prep sessions have run on disposable VM clones with logged taps and
  preserved evidence (live-prep, card-select, turn-boundary, turn-retest,
  dismiss-retest); no measured capture window was run in them. Item (B)
  (the full turn boundary) remains PARKED after repeated failures: no live
  dismissal coordinate or template is validated.
- The driver is not validated against a guest. A `live` command exists,
  but the current branch's settle/polling and results-display work is
  UNVALIDATED against a live guest; the offline suite mocks adb.
- The post-pick marker guard is merged on this branch but DEFAULT OFF
  (`marker_confirm.enabled` is false). Real badge recognition is
  unvalidated: the positive path is a synthetic fixture, and the only real
  images are saved-frame negatives (no badges or two badges).
- The next step is piggyback validation in a prep VM session, never
  inside a measured window (see the live hard rule below).
- The offline acceptance numbers come from recorded 1024x768 frames
  (see `evidence/`). They say the detector and policy behave on those
  frames; they say nothing about a live battle.
- What the driver deliberately cannot do: read enemy HP, read turn
  counters, recognise servants, fire skills, tap the Mystic Code, pick a
  support, use Command Spells, or score crits and brave chains. Anything
  it does not recognise is parked, never guessed.

## Layout

```
config/            JSON schema (documentation) and example configs
docs/              build report
evidence/          selftest evidence (JSONL logs, CSV results, manifest)
templates/         own templates cropped from ZEROSAIL screenshots
  PROVENANCE.tsv   source screenshot, crop rect, size and hash per template
tests/             unit and offline-replay tests
tools/             template builder and acceptance harness
zerosail_driver/   the package
```

<a name="install"></a>

## Getting started

Use Python 3.14.11 for the pinned offline environment. Create a dedicated venv and install the two
dependencies (never into the base environment):

```
python -m venv <venv-dir>
<venv-dir>\Scripts\python.exe -m pip install -r requirements.txt
```

Pinned dependencies are opencv-python-headless 5.1.0.95 (OpenCV 5.1.0)
and NumPy 2.5.5. The earlier offline baseline used Python 3.14.8.

## Usage

```
python -m zerosail_driver.cli config-validate --config config/example-fixed-slot.json
python -m zerosail_driver.cli dryrun --frames <dir-of-pngs-or-selection.tsv> --config config/example-fixed-slot.json --out <dir>
python -m zerosail_driver.cli live --config <json> --i-understand-live [--frames-out <dir>] [--max-steps <n>]
python -m zerosail_driver.cli selftest
python tools/run_selftest.py            # acceptance harness, writes evidence/
```

`dryrun` consumes recorded frames in order (a single image, a directory
of PNGs, a TSV with an `abs_path` column, or a path list), replays them
through the detector and policy, records taps in memory and writes one
JSONL audit line per frame plus annotated decision screenshots. It never
spawns adb.

`live` is the only command that spawns adb, and it is UNVALIDATED against a
guest. It drives the current guest over the pinned adb binary
(`E:\digitalis\part2\sdk\platform-tools\adb.exe`) and the pinned serial
`127.0.0.1:5556`: explicit `adb connect`, then `adb devices` must list
exactly that serial in state `device`, then each step captures a frame with
`exec-out screencap -p`, detects, decides, taps with `shell input tap x y`,
waits `render_wait_ms` for the next screen and audits. Card taps are paced
by `tap_delay_ms`; the Attack tap is bridged - after the final card tap the
driver waits `pre_attack_settle_ms`, then polls every `render_wait_ms` until
the screen is strictly ATTACK_READY or the `post_card_timeout_ms` deadline
(wall time, so processing is included) expires, and taps Attack only on
confirmation while the deadline is still in force; the next screen then
waits `render_wait_ms`.
Taps are limited to
the configured card slots, the Attack button and the NP card coordinate;
anything unrecognised parks with zero taps.

Live consent requirements (all of them, or the command refuses before adb
is touched):

1. the explicit `--i-understand-live` flag;
2. `consent.live_taps=true` in the config;
3. `consent.live_serial="127.0.0.1:5556"` in the config.

`np-aware` configs (or any config with `np.enabled=true`) are refused live
until NP-charged detection is calibrated: no charged frame exists in the
evidence and `np.charge_threshold` 55.0 is uncalibrated (an uncharged gauge
has read up to 54.94). Only `fixed-slot` may run live.

HARD RULE: NEVER run `live` inside a measured capture window. The D-2
combined-instrument validation (direct tracefs + the 240 ms SurfaceFlinger
sampler with an explicit clock mapping) comes first, and driver validation
piggybacks on an already-required prep VM session with the sole VM operator.
The driver is a tap source and a screen capturer: it must never share a
window with a measurement.

Timing defaults (`tap_delay_ms` 200, `pre_attack_settle_ms` 1000,
`post_card_timeout_ms` 45000, `render_wait_ms` 800) are conservative
starting values, not measured guarantees: `render_wait_ms` 800 came from a
single prep-session observation, and the pre-Attack values follow the same
limited observation that the Attack tap needs a longer settle than a card
tap. They are not universally validated. The post-card wait polls the screen
and only bridges the Attack tap on a strict ATTACK_READY detection, parking
otherwise. This does not resolve or unpark
item (B) (the turn-boundary work stays parked by user decision), and it does
not authorize a live run. The live command also enforces that a tap sequence
ends with the configured Attack coordinate and parks with zero taps
otherwise. An optional results-display template can classify the chain-bonus
results screen as its own state - never as card selection or attack-ready -
and the driver then takes at most one configured, allowlisted dismissal tap
(capped by `results_dismiss.max_taps`) or parks; the template and coordinate
are UNVALIDATED, and the recorded center-tap attempts did NOT clear that
display. The legacy non-dry-run `Driver` path, if called directly by
library users, shares the configured `tap_delay_ms` (default 200); the only
CLI path that constructs `Driver` is `dryrun` with `DryRunTransport`, which
never sleeps.

`--frames-out` saves every captured frame byte-exactly plus `audit.jsonl`.
Without it the audit goes to `live-<UTC>/audit.jsonl` in the current
directory and frames are not saved. `--max-steps` defaults to 1 (one
captured/decision frame), which is the safest default for an unvalidated
driver. Exit codes: 0 = clean stop (max steps, policy completion or PARK),
1 = transport/detection error during the run, 2 = refused before driving or
bad arguments.

## Config

The config is a JSON document; `config/schema.json` documents it and
`zerosail_driver/config.py` is the authoritative validator. Unknown keys
are rejected. Coordinates are in 1024x768 screenshot/guest space.

| key | meaning |
|---|---|
| `config_version` | must be 1 |
| `mode` | `fixed-slot` or `np-aware` |
| `thresholds.compare` | presence threshold for one template (default 0.05, FGO-py's published default) |
| `thresholds.select` | argmin threshold over several templates (default 0.20) |
| `cards.slot_coords` | three card tap points, default (130,520) (320,520) (510,520) |
| `cards.order` | tap order as a permutation of the three slots |
| `cards.attack_coord` | attack tap point, default (915,590) |
| `wave.source` | `static`, `filename` (regex named group `wave`) or `increment_after_attack` |
| `np.enabled` | arm the NP policy |
| `np.servant_slot` | which servant (0..2) must read as NP-charged |
| `np.wave` | wave at which the NP may fire |
| `np.card_coord` | where the NP card will be tapped (required when enabled) |
| `np.charge_threshold` | charge gauge mean brightness treated as charged (default 55.0) |
| `consent.live_taps` | must be true before AdbTransport will even construct |
| `consent.live_serial` | must equal the pinned serial `127.0.0.1:5556` |
| `park_on_unknown` | must be true; unrecognised screens park |
| `results_dismiss.enabled` / `.coord` / `.template` / `.max_taps` | optional chain-bonus results-display handling: template path (null = the state can never be detected), one allowlisted dismissal tap per detected display capped by `max_taps` (default disabled; template and coordinate UNVALIDATED) |
| `tap_delay_ms` | live only: delay between consecutive card taps (default 200) |
| `pre_attack_settle_ms` | live only: one-time wait after the final card tap before post-card polling (default 1000) |
| `post_card_timeout_ms` | live only: wall-clock deadline for the post-card polling wait (processing time included); not ATTACK_READY within it parks (default 45000) |
| `render_wait_ms` | live only: poll interval during the post-card wait, and settle time after a tap sequence before the next screencap (default 800) |
| `adb_timeout_ms` | live only: subprocess timeout for every adb call; a timed-out call becomes a transport error - during a step it parks without Attack, before the first step it exits with an error (default 30000) |
| `templates_dir` | optional template directory override |

`fixed-slot` taps three fixed card points then Attack. `np-aware` does
the same but, when the configured wave is reached and the configured
servant's charge gauge reads as charged, taps the NP card first and only
two face cards after it. Both modes are non-adaptive by default: no
skills, no Mystic Code, no support selection, no Command Spell.

Warning: the NP charge threshold is inherited from FGO-py's published
method and has never been calibrated on a guest. On the recorded card
frames the uncharged gauge reads up to 54.94, dangerously close to 55.
Do not enable `np-aware` on a live guest before calibrating.

## Detection

Templates are matched with `cv2.matchTemplate` and `TM_SQDIFF_NORMED`,
optionally with an alpha mask, exactly the FGO-py matching method. Our
templates are cropped natively at 1024x768 from ZEROSAIL evidence
screenshots, so no crop+upscale step is applied; the prior offline test
showed upscaling is unnecessary when native templates exist. If native
matching had underperformed, the driver could have reused the validated
96-px-border crop + 1.25x upscale pipeline instead; it did not need to.

Detected: card-selection screen, the five face-card colours, weak and
resist overlays, NP charge gauges and the Attack button. Not detected:
anything requiring OCR, servant faces, enemy HP or chain logic.

States: `CARD_SELECTION` (all five card colours recognised),
`ATTACK_READY` (Attack button recognised, no card colours), `UNKNOWN`
(anything else). `ATTACK_READY` and `UNKNOWN` both park: the driver
refuses to guess whether an attack was already issued.

## Audit log

One JSONL record per processed frame: host UTC timestamp, frame path and
SHA-256, detected state, per-template match scores, wave, turn, chosen
action, tap coordinates, and `dry_run` / `live` markers. Live records add
`device`, `render_wait_ms`, `tap_delay_ms`, `pre_attack_settle_ms`,
`post_card_timeout_ms` and, when the post-card wait ran, a `post_card_wait`
object (polls, elapsed_ms, last_state, plus `expired`, `transport_error`
and marker fields when they apply). When a results template is
configured, the per-frame `scores` also include a `results` match. The
driver never reads,
logs or hashes credentials or account data.

## Templates and provenance

Six own templates: attack, arts, quick, buster, weak, resist. Each is a
native 1024x768 crop from a ZEROSAIL evidence screenshot; the source
screenshot path, its hash, the crop rect, the size and the template hash
are recorded in `templates/PROVENANCE.tsv`, and the report in `docs/`
repeats the table. Rebuild with `python tools/build_templates.py`.

## D-6 tool-hash manifest

`tools/d6_manifest.py` is an offline generator/verifier for the D-6 tool
freeze. It records the SHA-256 of explicitly listed tool files, configuration
files and the rendered D-2 plan in one JSON manifest
(`d6-tool-manifest/1`: the declared root plus sorted `path`/`role`/`sha256`/
`size` entries), and later verifies that a tree still matches it:

```powershell
python tools/d6_manifest.py generate --root . --manifest d6-manifest.json `
    --tool zerosail_driver/live.py --config config/example-fixed-slot.json `
    --plan out/d2-plan.json
python tools/d6_manifest.py verify --root . --manifest d6-manifest.json
```

Generation resolves and hashes everything before writing anything, and
refuses missing files, duplicate paths, unknown roles and paths outside the
declared root (symlinks are followed). Verification fails closed on a missing
file, a hash or size mismatch, duplicate entries, a path that escapes the
root, a manifest recorded for a different root, or a malformed manifest, and
reports every error it finds. Exit codes: 0 success, 1 any error.

The verifier establishes file integrity only. It grants no authorization:
Stage-A and D-2 remain separate decisions, both currently withheld.

## D-5 authorization record validator

`tools/d5_authorization.py` validates a proposed D-5 authorization record
offline:

```powershell
python tools/d5_authorization.py check --record d5.json `
    --now 2026-12-18T21:00:00Z --base-disk images/base.qcow2 --plan out/d2-plan.json
```

The record (`d5-authorization-record/1`) must carry a resolved
`authorization_reference`, `operator`, `session`, `prereg_version`, an
`issued_at`/`expires_at` window (`YYYY-MM-DDTHH:MM:SSZ`), base-disk and plan
references with lowercase SHA-256 values, the approved `workload` (quest,
wave, party, speed policy, non-negative AP cap), a quiet-window reference
with rules, and explicit confirmations. Its scope must be exactly
`d2_combined_validation` with `stage_a` and `seventy_second_capture` both
`false`.

The checker rejects incomplete, expired, not-yet-valid, mismatched (when
`--base-disk`/`--plan` files are supplied) and placeholder records
(`UNRESOLVED`, `TBD`, `N/A`, `PENDING`, and unfilled template fields),
unknown fields included.

When `--base-disk` or `--plan` is supplied, its resolved path and SHA-256
must match the corresponding record reference. Relative paths are resolved
against the process working directory, with symlinks resolved and host
case normalization applied. Without a supplied file, its reference is
checked for shape only.

When `--plan` is supplied, selected header and session fields are checked
(`d2-combined-runner/1`, plan-only flags and status, loopback serial, stdio
QMP). Authorization reference, operator, base disk, workload, quiet window
and AP cap must match the record. This is not full D-2 plan schema validation
or evidence that the plan is executable.

**Record validation is not MASTER approval.** A record is a claim about an
approval; the tool cannot verify that the approval exists and never grants
authorization. Exit 0 means the document is well formed and in scope - the
authorization reference must still be checked against the real approval
record by the operator. Duplicate JSON keys at any depth are rejected.
Stage-A, D-2 and the 70 s capture remain separate, withheld decisions.

## Documentation

- [Technical documentation](docs/)
- [Usage](#usage)
- [Licensing and provenance](#licensing)

## Licensing

The driver is an independent reimplementation of a published method
(template matching with an alpha mask, thresholds 0.05/0.2, and the
crop geometry needed to find each UI element). No FGO-py code and no
FGO-py template asset is vendored here: all templates are our own crops
of our own screenshots. FGO-py is licensed AGPL-3.0; it was read as a
method reference only. The driver has no license file yet - the licensing
choice for this repository is the owner's decision.

## Next step conditions

1. The D-2 combined-instrument validation (direct tracefs + 240 ms
   SurfaceFlinger sampler with an explicit clock mapping) comes first.
2. Driver validation happens in a prep VM session by piggybacking on an
   already-required launch, never inside a measured capture window.
3. No capture is authorised by this repository's results.

Gauge, restated only and unchanged by this work: confidence 10% (6-25),
score 45/100, canonical anim p90 [P1] 60.2 ms, target <=33.3 ms.
