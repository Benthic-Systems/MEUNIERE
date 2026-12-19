"""Action policy: the FGA-style brain.

Two modes are supported:

* ``fixed-slot``: tap three fixed card coordinates in a configured order,
  then tap Attack.  This replicates the Stage 3 / matched-1024x768 macro
  and makes no card-type decision.
* ``np-aware``: the same, except that when the configured wave is reached
  and the configured servant's NP charge gauge reads as charged, the
  configured NP card coordinate is tapped first and only two face cards
  follow (three cards plus Attack is the game maximum).

Both modes are deliberately non-adaptive: no skills, no Mystic Code, no
support selection, no Command Spell, no crit or chain scoring.  Any
screen that cannot be recognised is parked, never guessed.
"""

import re

from . import detection

MAX_SELECTABLE_CARDS = 3


class WaveError(ValueError):
    """Raised when the wave counter cannot be resolved."""


class Action:
    """One decision: either a tap sequence or a park."""

    __slots__ = ("kind", "taps", "reason", "park")

    def __init__(self, kind, taps, reason, park=False):
        self.kind = kind
        self.taps = tuple((int(x), int(y)) for x, y in taps)
        self.reason = reason
        self.park = park

    def __eq__(self, other):
        return (isinstance(other, Action) and self.kind == other.kind
                and self.taps == other.taps and self.reason == other.reason
                and self.park == other.park)

    def __repr__(self):
        return "Action(kind=%r, taps=%r, park=%r, reason=%r)" % (
            self.kind, self.taps, self.park, self.reason)


def park_action(reason):
    return Action("park", (), reason, True)


def decide(state, cfg, wave):
    """Choose an action for one detected frame."""
    if state.state == detection.STATE_RESULTS_DISPLAY:
        dismiss = cfg["results_dismiss"]
        if dismiss["enabled"] and dismiss["coord"] is not None:
            return Action(
                "dismiss", [tuple(dismiss["coord"])],
                "results display: configured dismissal tap "
                "(coordinate UNVALIDATED against a guest)")
        return park_action(
            "results display detected; dismissal is unconfigured or "
            "unvalidated - parking")
    if state.state == detection.STATE_ATTACK_READY:
        return park_action(
            "attack button visible but no selectable card colours; "
            "refusing to guess whether the attack was already issued")
    if state.state != detection.STATE_CARD_SELECTION:
        return park_action("unrecognised screen: " + state.detail)

    cards = cfg["cards"]
    slots = [tuple(p) for p in cards["slot_coords"]]
    order = list(cards["order"])

    # The 5/5 colour readiness above is the only pre-tap card check.  The
    # optional post-pick marker confirmation is NOT evaluated here: it can
    # only see evidence that exists after the card taps, so the live
    # session performs it in the post-card poll before the Attack bridge
    # (see live.LiveSession._await_attack_ready).

    attack = tuple(cards["attack_coord"])
    np_cfg = cfg["np"]

    if np_cfg["enabled"] and wave == np_cfg["wave"]:
        servant = np_cfg["servant_slot"]
        if not state.np_available[servant]:
            return park_action(
                "NP policy armed for wave %d servant slot %d but the charge "
                "gauge did not read as charged (means %s threshold %.1f)"
                % (wave, servant,
                   ["%.2f" % v for v in state.np_gauge_means],
                   np_cfg["charge_threshold"]))
        taps = [tuple(np_cfg["card_coord"])]
        taps += [slots[order[0]], slots[order[1]]]
        taps.append(attack)
        return Action("tap_sequence", taps,
                      "np-aware: NP card + %d face cards + attack"
                      % (MAX_SELECTABLE_CARDS - 1))

    taps = [slots[i] for i in order]
    taps.append(attack)
    return Action("tap_sequence", taps,
                  "fixed-slot: card order %s + attack" % (order,))


class WaveTracker:
    """Resolve the current wave from the configured source."""

    def __init__(self, wave_cfg):
        self._cfg = wave_cfg
        self._value = int(wave_cfg["value"])

    def current(self, frame_source):
        source = self._cfg["source"]
        if source == "static":
            return self._value
        if source == "increment_after_attack":
            return self._value
        if source == "filename":
            match = re.search(self._cfg["pattern"], frame_source or "")
            if not match:
                raise WaveError(
                    "wave.source is filename but %r does not match %r"
                    % (frame_source, self._cfg["pattern"]))
            return int(match.group("wave"))
        raise WaveError("unsupported wave source %r" % (source,))

    def note_attack(self):
        if self._cfg["source"] == "increment_after_attack":
            self._value += 1
