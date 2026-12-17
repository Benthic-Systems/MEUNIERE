# Capture-labeling protocol for results-display validation (future prep session)

Date: 2026-12-17
Status: draft protocol only. No VM, emulator, adb or guest was used to write
it. Item (B) remains PARKED; this document neither authorizes a capture nor
claims any live validity.

## Why this protocol exists

Three offline audits of the existing evidence all failed held-out
evaluation:

- the candidate results-display template detects only frames from the
  session that produced it (cross-session held-out TP 0 / FN 9 / FP 0 /
  TN 535 at the frozen 0.05 compare threshold);
- a learned grid-crop template was unstable (0 TP in one direction,
  4 TP in the other, with false positives);
- a JP title-region prototype had no training separation in either
  direction and its multi-template variant produced false positives on
  card-selection screens.

The shared root cause is not the matching method alone: the existing
frames are not exhaustively labelled, so "negative" pools may contain
results-display frames and evaluation choices are not reproducible. The
dismissal coordinate (512,384) is likewise unvalidated - the recorded
center taps did not clear the display.

## Session structure

- One authorized VM run = one session with a unique session id
  (`<UTC timestamp>` used in the evidence dir name). Never pool frames
  from different sessions under one id.
- Derivation and held-out sessions MUST be different runs. A session used
  to pick a crop, template or rule may never be used to report success.
- Minimum for a useful study: 3 sessions (1 derivation + 2 held-out).
  Two sessions can only ever give one-directional, weak results.

## What to capture

Poll the screen (screencap only, no instrumentation) every 1-2 s through
the named phases, and additionally at every state transition:

1. Title / loading / home / news dialogs.
2. Quest map, node detail, party screen, support selection.
3. Battle command phase BEFORE any card is tapped (needed to label
   ATTACK_READY truth).
4. Card-selection screen with 5 cards visible.
5. After each card tap: the "3 cards selected, awaiting Attack" preview.
6. After the Attack tap: the attack animation and the chain-bonus
   results display, polled until it clears or a bounded wait expires.
7. The next command phase (to prove the display cleared).
8. Victory screen if it appears.

Every tap/swipe is logged (time, coordinates, purpose, resulting
screenshot) as in the MEUNIERE runbook.

## Per-frame labels

One row per captured frame in `labels.tsv` (ASCII, tab-separated):

```
session_id  frame_file  utc  guest_uptime_s  phase  state_label
attack_visible  card_colors  results_visible  produced_by  notes
```

- `session_id`: the run's evidence-dir timestamp.
- `frame_file`: file name; raw frames preserved, never cropped in place.
- `utc`, `guest_uptime_s`: taken at capture time.
- `phase`: menu / command / card-select / post-card-preview /
  attack-animation / results-display / victory / loading / dialog /
  unknown.
- `state_label`: the human-verified truth, one of RESULTS_DISPLAY,
  CARD_SELECTION, ATTACK_READY, POST_CARD_PREVIEW, COMMAND, OTHER.
  A frame that cannot be labelled with confidence is `AMBIGUOUS` and is
  excluded from both classes - never forced into a class.
- `attack_visible`: human yes/no for the Attack button.
- `card_colors`: how many of the five card colours a human sees.
- `results_visible`: human yes/no for the chain-bonus results display.
- `produced_by`: the tap or action that led to this frame.
- `notes`: visible JP/EN text, dialogs, anomalies.

EVERY frame in a session is labelled, including boring ones. An
unlabelled frame is a hole that hides false positives.

## Positive/negative balance

- Positives: results-display frames. They persist for a long time, so a
  session should easily yield 30+ fully labelled positives at several
  moments (early, mid, late) of the display.
- Negatives: require at least the confusable classes -
  card-selection (5/5 colours), command phase (attack visible and not),
  post-card preview, attack/overkill animation, loading, victory,
  dialogs - each with >= 20 frames per class across the held-out
  sessions if the flow naturally provides them.
- Keep the natural imbalance (negatives vastly outnumber positives) and
  report per-class counts; do not oversample by duplicating frames.

## Held-out rules

1. Predeclare, before looking at held-out frames: the matching method
   (TM_SQDIFF_NORMED), the threshold (0.05, never relaxed), the
   acceptance criterion, and the derivation session(s).
2. Derive every crop/template/rule from derivation-session labels only.
3. Evaluate once on each held-out session; report every session
   including failures.
4. No post-hoc crop or threshold changes after seeing held-out scores.
   A changed method starts a new, separately labelled study.
5. Report per-session confusion (TP/FN/FP/TN) and the exact frame names
   of every miss and false positive.

## Dismissal-coordinate validation

Only in an authorized session, with the display visible and the battle
already at a safe state:

1. Screenshot before.
2. Exactly ONE configured tap (coordinate predeclared).
3. Screenshots at fixed offsets (+1 s, +3 s, +10 s, +30 s).
4. Label whether the display cleared AND whether the next command
   phase was reached.

A coordinate is validated only if the before/after screenshots show the
display gone and the flow advanced. The recorded 512,384 attempts failed
and stay recorded as failures. AP/battle cost of each attempt is spent
once - plan accordingly, no refills.

## ATTACK_READY truth

Label command-phase frames by eye (Attack visible yes/no, card colours
counted). The driver's ATTACK_READY (attack present and 0/5 colours) is
unvalidated on the guest - one recorded command phase classified
UNKNOWN with attack present and 1/5 colours. Compare detection against
human labels, never the reverse.

## Forbidden claims

Labels are not performance data. This protocol produces no
frame-time/FPS/stable-30/gauge/A-vs-B claim, does not close item (B), and
does not authorize live execution. Threshold relaxation or reinterpreting
the frozen rules after seeing held-out scores is forbidden. Frames may
never be captured inside a measured window or during a D-2 run.

## How it feeds validation

- Template adoption requires: predeclared rule, derivation from one
  session, TP >= 80% of labelled held-out positives, FP = 0 on labelled
  held-out non-results, in EVERY held-out session (a predeclared target,
  not yet achieved).
- Dismissal coordinate adoption requires the before/after transition
  proof above.
- Any failure is reported in full and keeps item (B) parked.

## Operator checklist

- [ ] Authorization stated for this single session; STOP conditions known.
- [ ] VM/adb gates passed, tap log started, session id fixed.
- [ ] Every captured frame labelled before the session closes.
- [ ] labels.tsv ASCII + manifest with size and SHA-256 per file.
- [ ] Derivation and held-out sessions kept separate.
- [ ] Disks restored and hashes verified per the runbook.
- [ ] Report states all limitations; item (B) status unchanged unless a
      predeclared criterion was met and reviewed.
