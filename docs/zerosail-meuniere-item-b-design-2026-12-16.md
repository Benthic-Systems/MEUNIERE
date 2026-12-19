# MEUNIERE item (B) design note - state-polling wait and dismissal

Date: 2026-12-16
Status: design proposal only. No VM, emulator, adb or guest
was used. Item (B) remains parked by user decision (2026-12-16); this note
exists so a future, explicitly authorized prep session has a concrete
prerequisite to implement and test.

Update 2026-12-17 (offline only): the state-polling wait and Attack bridge
mechanism from item 2/4 below is now implemented in `live.py` (bounded
poll after the last card tap; the Attack tap is sent only on a strict
ATTACK_READY detection, otherwise the step parks) with mocked tests. The
results-display state (1) now also exists as an optional, template-gated
`RESULTS_DISPLAY` state that is never card-selection or attack-ready, and
the dismissal action (3) is implemented as a config-gated, allowlisted,
capped tap (`results_dismiss`) - but the real template and any dismissal
coordinate remain UNVALIDATED (the candidate template did not match the
prior failure frames across sessions; the recorded center taps did not
clear the display). The mechanism is unvalidated against a guest and item
(B) remains PARKED. No VM or adb was used for this update.

## Problem recap (from zerosail-meuniere-turn-dismiss-retest-2026-12-16.md)

Three attempts (10 s settle, 45 s settle, 45 s + two center dismiss taps) all
parked on UNKNOWN. Root cause: after the turn-1 Attack tap the game shows the
chain-bonus results display ("全カードQuick効果獲得! / -1st Bonus- Quick" with
five card-like panels) for ~80 s with enemy-elimination-shortening OFF. That
display has card-coloured panels, so seq 2 scored colors 3/5 and the driver
correctly refused it. No Attack button ever appeared, so the predeclared
operator bridge tap could not be made. The driver's single fixed settle
(render_wait_ms) is insufficient and the state vocabulary has no way to
distinguish the results display from a real command phase.

## Proposed design (not implemented)

1. Add a new detected state, e.g. STATE_RESULTS_DISPLAY, recognized by a
   dedicated template for the chain-bonus title text or panel layout, with a
   distinct template (crop it from the existing evidence screenshots
   settle-02.png / settle-03.png / post-run-fresh-2.png; provenance recorded
   in templates/PROVENANCE.tsv). It must score as a PARK-or-wait state, never
   as CARD_SELECTION, so the card-colour near-match can no longer mislead.

2. Replace the fixed render_wait_ms sleep with a state-polling wait: after a
   tap_sequence, poll (screencap + detect) every short interval (e.g. 1-2 s)
   until either CARD_SELECTION/ATTACK_READY is detected or a bounded timeout
   elapses; only then decide. The existing render_wait_ms becomes the poll
   interval cap, not a blind sleep.

3. Add an explicit, logged dismissal action that clears the results display
   (the correct tap/region is NOT yet known - the center tap at (512,384) did
   not clear it in attempt 3). The dismissal must be a configured, allowlisted
   coordinate verified by before/after screenshots in a prep VM session; until
   verified it stays unconfigured and the driver parks.

4. Only after (1)-(3) are validated may an explicit Attack bridge be made, and
   only on a visible ATTACK_READY screen, with the existing allowlist and
   zero-tap-on-unknown rules intact.

## What this note does NOT do

- Does not change live.py, detection.py or policy.py.
- Does not run a VM, adb or any guest.
- Does not retry coordinates or run item (B) again.
- Does not claim item (B) is resolved.

## Resume prerequisite (unchanged)

A state-polling wait plus a dismissal that actually clears the chain-bonus
results display, then an explicit Attack bridge. Item (B) stays parked until
the user explicitly asks to resume and a prep VM session validates (1)-(3).