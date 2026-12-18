"""Offline model of post-tap pick confirmation via in-image markers.

This module is the ONLY consumer of marker observations.  Nothing in
``detection.py`` recognises numbered badges, so no validated visual
source exists; observations must be injected explicitly (offline
fixtures).  Every caller must fail closed: anything other than a fresh,
unambiguous 1st/2nd/3rd match on the configured slots is unverified.

Freshness is judged against a pre-tap baseline: a marker observation that
is identical to (or reuses a marker from) the frame captured before the
card taps cannot be distinguished from a badge left over from an earlier
turn, so it is rejected.  One frame alone can never prove freshness: a
None or unreadable baseline is UNKNOWN and can never authorize a pick.

Scratch-only model: no live driver behavior is promoted.
"""

COMPLETE = "complete"

# The pre-tap baseline could not be read (None, a bare number, a string,
# booleans, ...).  It is not evidence of a stale badge, but it is a
# permanent inability to prove freshness for this turn, so it is grouped
# with the rejecting verdicts and never with "missing"/"unreadable".
UNKNOWN_BASELINE = "unknown-baseline"

# Verdicts that are positive evidence of bad state, as opposed to the mere
# absence of evidence ("missing"/"unreadable").
REJECTED = frozenset(
    ("stale", "ambiguous", "duplicate", "wrong-slot", "invalid-order",
     UNKNOWN_BASELINE))


def _is_int(value):
    """True for a real int, never for bool (bool is an int subclass)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_order(order):
    """Exactly three distinct, non-negative int slots (1st/2nd/3rd pick)."""
    if not isinstance(order, (list, tuple)) or len(order) != 3:
        return False
    seen = set()
    for slot in order:
        if not _is_int(slot) or slot < 0 or slot in seen:
            return False
        seen.add(slot)
    return True


def _normalize(observed):
    """Normalise slot -> markers, or None when the observation is malformed.

    Accepted shape: a dict of non-negative int slots to sets/lists/tuples
    of 1-based int marker numbers.  Booleans (slots or markers), strings,
    numbers standing in for a collection, mappings, floats and None are all
    malformed: callers must park rather than coerce them.
    """
    if not isinstance(observed, dict):
        return None
    normalized = {}
    for slot, marks in observed.items():
        if not _is_int(slot) or slot < 0:
            return None
        if isinstance(marks, (str, bytes, dict)):
            return None
        if not isinstance(marks, (set, frozenset, list, tuple)):
            return None
        values = set()
        for mark in marks:
            if not _is_int(mark) or mark < 1:
                return None
            values.add(mark)
        if values:
            normalized[slot] = frozenset(values)
    return normalized


def classify_picks(order, observed, baseline=None):
    """Classify injected marker observations.

    order: intended slot indices in tap order, e.g. [0, 1, 2]; must be
        exactly three distinct non-negative ints.
    observed: mapping slot -> collection of marker numbers seen there.
    baseline: marker observation from the frame captured BEFORE the taps
        (same shape).  Any marker still present on the same slot is
        treated as stale/ambiguous, and an observation identical to a
        non-empty baseline is classified "stale".  None or a malformed
        value means the baseline is UNKNOWN and the result is
        "unknown-baseline" - never "complete".

    Returns "complete" only when every intended slot carries exactly its
    expected marker (order[i] -> {i + 1}), nothing else, and none of it was
    already visible before the taps.  Otherwise returns a short unverified
    reason: "invalid-order", "unreadable", "unknown-baseline", "missing",
    "stale", "ambiguous", "duplicate" or "wrong-slot".
    """
    if not _valid_order(order):
        return "invalid-order"
    obs = _normalize(observed)
    if obs is None:
        return "unreadable"
    if baseline is None:
        return UNKNOWN_BASELINE
    base = _normalize(baseline)
    if base is None:
        return UNKNOWN_BASELINE

    if base and obs == base:
        return "stale"

    expected = {slot: index + 1 for index, slot in enumerate(order)}
    for slot in obs:
        if slot not in expected:
            return "wrong-slot"

    counts = {}
    for slot, marks in obs.items():
        if len(marks) > 1:
            return "duplicate"
        for mark in marks:
            counts[mark] = counts.get(mark, 0) + 1
    if any(count > 1 for count in counts.values()):
        return "duplicate"

    for slot, marks in obs.items():
        if base.get(slot, frozenset()) & marks:
            return "ambiguous"

    for slot, want in expected.items():
        got = obs.get(slot)
        if not got:
            return "missing"
        if got != frozenset((want,)):
            return "wrong-slot"
    return COMPLETE


def confirm_picks(order, observed, baseline=None):
    """order: list of intended slot indices (e.g., [0, 1, 2]).
    observed: mapping slot -> set of marker numbers seen on that slot.
    baseline: optional pre-tap observation (see classify_picks).
    Returns "complete" or "unverified"."""
    verdict = classify_picks(order, observed, baseline)
    return COMPLETE if verdict == COMPLETE else "unverified"
