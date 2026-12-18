# Live command design note

Date: 2026-12-16
Status: implemented, offline-tested with mocked adb, NOT yet validated
against a guest.

## What was added

`python -m zerosail_driver.cli live --config <json> --i-understand-live
[--frames-out <dir>] [--max-steps <n>]`

The command drives the current guest through the existing `AdbTransport`
(pinned adb `E:\digitalis\part2\sdk\platform-tools\adb.exe`, pinned serial
`127.0.0.1:5556`). It is the only CLI command that may spawn adb.

## Gates (all required, checked before any adb call)

1. `--i-understand-live` on the command line.
2. `consent.live_taps=true` in the config.
3. `consent.live_serial="127.0.0.1:5556"` in the config.

`np-aware` mode and any config with `np.enabled=true` are refused live
until NP-charged detection is calibrated. No charged frame exists in the
evidence and the threshold 55.0 is inherited from FGO-py; the uncharged
gauge has read up to 54.94. Only `fixed-slot` may run live.

## Loop

1. `adb connect 127.0.0.1:5556`.
2. `adb devices`; fail closed unless exactly the pinned serial is listed
   in state `device`.
3. Capture: `adb -s 127.0.0.1:5556 exec-out screencap -p`.
4. Hash (SHA-256 of the PNG bytes), decode, detect, decide.
5. If the action is a tap sequence: verify every coordinate is one of the
   configured card slots, the Attack button or the NP card coordinate,
   and that the final tap is the configured Attack coordinate (otherwise
   park with zero taps). Then tap the card taps (`adb -s <serial> shell
   input tap x y`) paced by `tap_delay_ms`, wait `pre_attack_settle_ms`
   once, and poll (screencap + detect every `render_wait_ms`, bounded by
   `post_card_timeout_ms`) until the screen is strictly ATTACK_READY.
   Only then is the Attack tap bridged; if it is not confirmed in time the
   step parks (the already-sent card taps are recorded in the audit
   action). Nothing sleeps after Attack itself. A sequence with fewer than
   two taps gets no settle or polling.
6. Audit one JSONL line (host UTC, frame hash, per-template scores,
   state, wave, turn, action, taps, `mode`, `live: true`, `device`,
   `render_wait_ms`, `tap_delay_ms`, `pre_attack_settle_ms`,
   `post_card_timeout_ms`, and `post_card_wait` when the wait ran),
   optionally save the frame
   byte-exactly under `--frames-out`.
7. Sleep `render_wait_ms` and repeat.
8. Stop on `--max-steps`, on policy completion (an action with no taps),
   or on PARK.

When an optional results-display template is configured, the chain-bonus
results screen is classified as its own `RESULTS_DISPLAY` state - never as
card selection and never as attack-ready. The step then takes at most one
configured, allowlisted dismissal tap (hard-capped by
`results_dismiss.max_taps` per run) and continues, or parks when dismissal
is unconfigured or the cap is reached. The template and the dismissal
coordinate are UNVALIDATED: the recorded center-tap attempts did not clear
that display, and no coordinate has been proven to.

An unrecognised frame produces a PARK record with the frame hash and zero
taps. A tap coordinate outside the allowlist also parks instead of
tapping. Exit codes: 0 clean stop (including PARK), 1 transport or
detection error during the run, 2 refused before driving.

## Safety rails

- The driver never recognises, and therefore never taps, shop, SQ,
  refill, purchase or credential screens; anything outside card selection
  parks.
- A tap sequence whose final tap is not the configured Attack coordinate
  parks with zero taps: the pre-Attack settle is keyed to the Attack
  coordinate, never to an unverified tap position.
- No host-mouse or GUI automation: only direct adb input taps.
- No airtest, no minitouch.
- The pinned serial check fails closed on a missing, extra or non-`device`
  serial.
- `max_steps` defaults to 1.

## What remains unvalidated

Everything that needs a real guest:

- NP-charged detection (refused live; no charged frame in the evidence).
- Live frame cadence: how long a screencap round trip takes, and whether
  the captured frame is the frame the policy acted on.
- Render wait timing: `render_wait_ms` 800 is a starting value from a
  single prep-session observation, not a validated universal guarantee;
  attack animations are seconds long, so the next frame may still be an
  animation frame (which parks). `pre_attack_settle_ms` 1000 and
  `post_card_timeout_ms` 45000 are likewise configurable starting values,
  not validated. The whole post-card poll + Attack bridge path is
  offline-tested only with mocked adb and a scripted detector: whether
  ATTACK_READY is ever detected on a real guest (the recorded command
  phase classified UNKNOWN with attack present but 1/5 card colours) is
  UNVALIDATED and must be measured in a prep VM session.
- Tap delivery and timing on the guest, and whether `input tap` needs a
  different coordinate space than the 1024x768 screencap (they coincide
  by design here).
- Template matching against live screencaps (colour format, scaling).
- Behaviour when FGO shows dialogs, loading screens, or the next turn
  before the policy expects it.
- The exact device state strings returned by the guest adb.

Live behaviour is UNTESTED against a guest until a prep VM session
validates it, and it must NEVER run inside a measured capture window: the
D-2 combined-instrument validation comes first, and the driver is both a
tap source and a screen capturer.

The tap-timing split (`tap_delay_ms` between card taps, then
`pre_attack_settle_ms` before Attack) is offline-tested only with mocked
adb. It is unvalidated against a guest, does not change item (B) status
(still parked), and does not authorize live execution.

The post-card state-polling wait and Attack bridge are also offline-only:
they are covered by mocked tests with a scripted detector. They do not
close item (B), do not prove the bridge can ever fire on a real guest, and
do not authorize live execution.

The results-display state and dismissal handling are likewise offline-only:
the template mechanism is tested with a synthetic template, but the real
candidate template is UNVALIDATED across sessions (it scored 0.73-0.78 on
the prior failure frames) and no dismissal coordinate has been verified to
clear the display. Item (B) remains PARKED.

## Tests

`tests/test_live.py` mocks `subprocess.run` (and the detector where a
frame state is needed). It pins the exact adb argv, fail-closed serial
checks, consent and np-aware refusals, park-with-zero-taps, the live audit
schema, and that dryrun/selftest never dispatch to the live command. No
test spawns a real process or touches a device.
