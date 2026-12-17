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
   park with zero taps), then `adb -s <serial> shell input tap x y` per
   tap. Consecutive card
   taps are separated by `tap_delay_ms`; immediately before the Attack tap
   the driver waits `pre_attack_settle_ms`, and nothing
   sleeps after Attack itself. A sequence with fewer than two taps gets no
   pre-Attack settle.
6. Audit one JSONL line (host UTC, frame hash, per-template scores,
   state, wave, turn, action, taps, `mode`, `live: true`, `device`,
   `render_wait_ms`, `tap_delay_ms`, `pre_attack_settle_ms`), optionally
   save the frame
   byte-exactly under `--frames-out`.
7. Sleep `render_wait_ms` and repeat.
8. Stop on `--max-steps`, on policy completion (an action with no taps),
   or on PARK.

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
  animation frame (which parks). `pre_attack_settle_ms` 1000 is likewise a
  configurable starting value based on the limited prep observation that
  the Attack tap needs a longer settle than a card tap. The correct waits
  or a state-polling wait must be measured in a prep VM session.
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

## Tests

`tests/test_live.py` mocks `subprocess.run` (and the detector where a
frame state is needed). It pins the exact adb argv, fail-closed serial
checks, consent and np-aware refusals, park-with-zero-taps, the live audit
schema, and that dryrun/selftest never dispatch to the live command. No
test spawns a real process or touches a device.
