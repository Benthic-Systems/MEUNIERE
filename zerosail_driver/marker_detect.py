"""Marker detector contract for post-card badge confirmation.

No real badge recognition exists in this project (``detection.py`` only
matches the card colours, the Attack button and the results display).  This
module therefore defines the INPUT/OUTPUT CONTRACT a future detector must
honour, plus the fail-closed bridge into ``marker_confirm``.  It ships no
recognizer that pretends to see badges.

INPUT
-----
One ``transport.Frame``:

* ``image``      decoded BGR frame (numpy array) - what a detector may read;
* ``source``     provenance string (file path or adb URI);
* ``sha256``     SHA-256 of the exact ENCODED frame bytes, as produced by
                 the transport.  This is the frame identity.

OUTPUT
------
One ``MarkerObservation`` per frame:

* ``frame_source``  provenance copied from the frame (audit only);
* ``frame_sha256``  frame identity copied from the frame - a detector must
                    never invent or cache it across frames;
* ``readable``      False when no badge evidence could be read (no
                    recognizer, decode failure, slot region absent, low
                    confidence).  ``picks`` MUST then be None;
* ``ambiguous``     True when the evidence conflicts (one badge claimed by
                    two slots, two badges on one slot, or confidence too
                    low to choose).  ``picks`` may keep the raw conflicting
                    values for the audit;
* ``picks``         mapping slot -> badge numbers, or None.  Slot indices
                    are 0-based card indices in the SAME index space as
                    ``cards.order`` / ``cards.slot_coords``.  Badge numbers
                    are 1-based ints: 1 = 1st, 2 = 2nd, 3 = 3rd.
* ``detail``        short human-readable reason; never credentials.

Only badge numbers 1..3 and non-negative int slots are valid; booleans,
strings, floats, bare numbers and None are invalid evidence.

BRIDGE
------
``guard_picks`` is the ONLY way detector output reaches
``marker_confirm.classify_picks``.  It returns a plain dict only when the
observation is readable, unambiguous AND its ``frame_sha256`` equals the
identity of the frame being classified.  Everything else returns None,
which the guard treats as unreadable - never as a pick.

This is an offline contract only: no VM, adb, game or capture involvement.
"""

import abc

BADGE_NUMBERS = frozenset((1, 2, 3))

_HEX = frozenset("0123456789abcdef")


def _is_int(value):
    """True for a real int, never for bool (bool is an int subclass)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_identity(value):
    """A lowercase 64-character hex SHA-256, or False."""
    return (isinstance(value, str) and len(value) == 64
            and all(ch in _HEX for ch in value))


class MarkerObservation:
    """One detector output for one frame (see the module docstring).

    Constructed directly, or via the ``unreadable`` / ``seen`` helpers.
    The constructor stores evidence as given; ``guard_picks`` validates it,
    so a malformed observation fails closed instead of being coerced.
    """

    __slots__ = ("frame_source", "frame_sha256", "picks", "readable",
                 "ambiguous", "detail")

    def __init__(self, frame_source, frame_sha256, picks=None,
                 readable=True, ambiguous=False, detail=""):
        self.frame_source = frame_source
        self.frame_sha256 = frame_sha256
        self.picks = picks
        self.readable = bool(readable)
        self.ambiguous = bool(ambiguous)
        self.detail = detail

    @classmethod
    def unreadable(cls, frame, detail):
        """No usable badge evidence for ``frame``."""
        return cls(getattr(frame, "source", None),
                   getattr(frame, "sha256", None),
                   picks=None, readable=False, detail=detail)

    @classmethod
    def seen(cls, frame, picks, ambiguous=False, detail=""):
        """Evidence read from ``frame`` (identity copied from it)."""
        return cls(frame.source, frame.sha256, picks=picks, readable=True,
                   ambiguous=ambiguous, detail=detail)

    def to_json(self):
        picks = self.picks
        if isinstance(picks, dict):
            rendered = {
                str(slot): (sorted(marks) if isinstance(
                    marks, (set, frozenset, list, tuple)) else repr(marks))
                for slot, marks in picks.items()}
        elif picks is None:
            rendered = None
        else:
            rendered = repr(picks)
        return {
            "frame_source": self.frame_source,
            "frame_sha256": self.frame_sha256,
            "picks": rendered,
            "readable": self.readable,
            "ambiguous": self.ambiguous,
            "detail": self.detail,
        }

    def __repr__(self):
        return ("MarkerObservation(frame_sha256=%r, readable=%r, "
                "ambiguous=%r, picks=%r)" % (
                    self.frame_sha256, self.readable, self.ambiguous,
                    self.picks))


def guard_picks(observation, frame):
    """Translate a detector observation into guard input, or None.

    Returns ``{slot: {badge, ...}}`` only when ALL hold:

    * ``observation`` is a MarkerObservation;
    * ``frame`` is present and ``observation.frame_sha256`` is a
      well-formed 64-character lowercase hex SHA-256 equal to its
      ``sha256`` (no stale or cross-frame evidence, and no None/empty/
      malformed identity that could match a degenerate frame);
    * ``observation.readable`` is true and ``observation.ambiguous`` false;
    * every slot is a non-negative int and every badge is 1, 2 or 3
      (real ints, never booleans).

    Anything else returns None: the guard classifies it as unreadable and
    never authorizes Attack from it.
    """
    if not isinstance(observation, MarkerObservation):
        return None
    # The identity must be a well-formed SHA-256 AND match the frame.
    # Equality alone is not enough: None == None, "" == "" or a non-hex
    # string would otherwise forward picks from an unidentifiable frame.
    identity = observation.frame_sha256
    if frame is None or not _valid_identity(identity):
        return None
    if identity != getattr(frame, "sha256", None):
        return None
    if not observation.readable or observation.ambiguous:
        return None
    picks = observation.picks
    if not isinstance(picks, dict):
        return None
    forwarded = {}
    for slot, marks in picks.items():
        if not _is_int(slot) or slot < 0:
            return None
        if not isinstance(marks, (set, frozenset, list, tuple)):
            return None
        values = set()
        for mark in marks:
            if not _is_int(mark) or mark not in BADGE_NUMBERS:
                return None
            values.add(mark)
        if values:
            forwarded[slot] = values
    return forwarded


class MarkerDetector(abc.ABC):
    """Interface for one-frame badge observation (see module docstring)."""

    @abc.abstractmethod
    def detect(self, frame):
        """Return a MarkerObservation for one transport.Frame."""


class NullMarkerDetector(MarkerDetector):
    """Default detector: always unreadable, never authorizes anything."""

    def detect(self, frame):
        return MarkerObservation.unreadable(
            frame, "no marker recognition available")
