"""Template matching for the native 1024x768 guest display.

Method follows the published FGO-py approach (TM_SQDIFF_NORMED with an
alpha mask, compare threshold 0.05, select threshold 0.2) but is an
independent reimplementation: no FGO-py code or template asset is
vendored.  Our templates are cropped natively at 1024x768 from ZEROSAIL
evidence screenshots (see templates/PROVENANCE.tsv), so no crop+upscale
step is applied.  That differs from FGO-py's 1280x720 upscale path; the
prior offline test showed upscaling is unnecessary when native templates
exist.

Detected states are limited to what the policy needs: card-selection
screen present, the five face-card colours, weak/resist overlays, NP
charge gauges and the Attack button.  No OCR, no servant faces, no enemy
HP, no chain logic.
"""

from dataclasses import dataclass

import cv2
import numpy as np

from .coords import game_rect_to_screen, round_rect
from .constants import NATIVE_HEIGHT, NATIVE_WIDTH

STATE_CARD_SELECTION = "CARD_SELECTION"
STATE_ATTACK_READY = "ATTACK_READY"
STATE_RESULTS_DISPLAY = "RESULTS_DISPLAY"
STATE_UNKNOWN = "UNKNOWN"

CARD_SLOTS = 5
COLOURS = ("Arts", "Quick", "Buster")
TEMPLATE_NAMES = ("attack", "arts", "quick", "buster", "weak", "resist")


def partial_color_note(n_colors, total=CARD_SLOTS):
    """Status note for a frame that is not a full card selection but has
    some (but not all) face-card slots positively selected."""
    return "color matches: %d/%d" % (n_colors, total)

# Full frame: the attack template is native, specific and small.
ATTACK_RECT = (0, 0, NATIVE_WIDTH, NATIVE_HEIGHT)


class DetectionError(RuntimeError):
    """Raised on template or frame problems."""


@dataclass(frozen=True)
class Match:
    score: float
    x: int
    y: int

    def to_json(self):
        return {"score": round(self.score, 6), "x": self.x, "y": self.y}


def card_badge_rect(slot):
    """Search rect for the colour label of card `slot`.

    Reference geometry (1280x720 game space): (80+257*slot, 537,
    131+257*slot, 581).
    """
    return round_rect(game_rect_to_screen(
        (80 + 257 * slot, 537, 131 + 257 * slot, 581)))


def overlay_rect(slot):
    """Search rect for weak/resist overlays.

    Reference geometry: (180+257*slot, 318, 226+257*slot, 417).
    """
    return round_rect(game_rect_to_screen(
        (180 + 257 * slot, 318, 226 + 257 * slot, 417)))


def np_gauge_rect(servant_slot):
    """NP charge gauge strip for one servant slot.

    Reference geometry: (144+319*slot, 679, 156+319*slot, 684).
    """
    return round_rect(game_rect_to_screen(
        (144 + 319 * servant_slot, 679, 156 + 319 * servant_slot, 684)))


@dataclass
class CardDetection:
    slot: int
    color: str
    color_scores: dict
    color_match: Match
    weak: Match
    resist: Match
    overlay: str

    def to_json(self):
        return {
            "slot": self.slot,
            "color": self.color,
            "color_scores": {k: v.to_json() for k, v in self.color_scores.items()},
            "weak": self.weak.to_json(),
            "resist": self.resist.to_json(),
            "overlay": self.overlay,
        }


def _jsonable_marks(marks):
    """Best-effort JSON-safe rendering of one marker observation.

    Valid observations are collections of ints and stay sorted ints.  Any
    other value (None, a bare int, a bool, a string, mixed types) is
    rendered as text so the audit writer cannot raise.
    """
    if isinstance(marks, (str, bytes)):
        return repr(marks)
    try:
        values = list(marks)
    except TypeError:
        return repr(marks)
    out = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            out.append(repr(value))
        else:
            out.append(value)
    try:
        return sorted(out)
    except TypeError:
        return [str(value) for value in out]


@dataclass
class FrameState:
    state: str
    detail: str
    attack: Match
    attack_present: bool
    cards: list
    np_gauge_means: list
    np_available: list
    results: Match = None
    # Post-pick marker observations (slot -> marker numbers).  No visual
    # source exists yet: detect() never fills this in, so it stays None
    # unless a caller injects explicit offline fixtures.  None means
    # unreadable and must fail closed in the policy gate.
    marker_picks: dict = None

    def scores_json(self):
        scores = {
            "attack": self.attack.to_json(),
            "cards": [card.to_json() for card in self.cards],
            "np_gauge_means": [round(v, 3) for v in self.np_gauge_means],
            "np_available": list(self.np_available),
        }
        if self.results is not None:
            scores["results"] = self.results.to_json()
        if self.marker_picks is not None:
            # Marker observations are usually None (no visual source), but
            # offline fixtures may inject malformed values.  Auditing must
            # never crash on them: park-on-unknown must stay fail-closed.
            if isinstance(self.marker_picks, dict):
                scores["marker_picks"] = {
                    str(slot): _jsonable_marks(marks)
                    for slot, marks in self.marker_picks.items()}
            else:
                scores["marker_picks"] = repr(self.marker_picks)
        return scores


class TemplateSet:
    """Loads the driver's own RGBA/BGR templates from a directory."""

    def __init__(self, directory):
        self.directory = directory
        self._templates = {}
        for name in TEMPLATE_NAMES:
            path = "%s/%s.png" % (directory.rstrip("/\\"), name)
            image = cv2.imread(path, cv2.IMREAD_UNCHANGED)
            if image is None:
                raise DetectionError("cannot read template %r" % path)
            mask = None
            if image.ndim == 3 and image.shape[2] == 4:
                alpha = np.ascontiguousarray(image[..., 3])
                bgr = np.ascontiguousarray(image[..., :3])
                if int(alpha.min()) < 255:
                    mask = alpha
            elif image.ndim == 2:
                bgr = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
            else:
                bgr = np.ascontiguousarray(image)
            self._templates[name] = (bgr, mask)

    def get(self, name):
        return self._templates[name]

    def names(self):
        return sorted(self._templates)


class Detector:
    """Template detector over one 1024x768 frame."""

    def __init__(self, templates_dir, thresholds, results_template=None):
        self.templates = TemplateSet(templates_dir)
        self.compare = float(thresholds["compare"])
        self.select = float(thresholds["select"])
        self.results_template = None
        if results_template is not None:
            image = cv2.imread(results_template, cv2.IMREAD_COLOR)
            if image is None:
                raise DetectionError(
                    "cannot read results template %r" % results_template)
            height, width = image.shape[:2]
            if height <= 0 or width <= 0:
                raise DetectionError(
                    "results template %r is empty (%dx%d)"
                    % (results_template, width, height))
            if height > NATIVE_HEIGHT or width > NATIVE_WIDTH:
                raise DetectionError(
                    "results template %r is %dx%d; it must fit within the "
                    "native %dx%d frame"
                    % (results_template, width, height,
                       NATIVE_WIDTH, NATIVE_HEIGHT))
            self.results_template = np.ascontiguousarray(image)

    def _loc(self, image, name, rect):
        x1, y1, x2, y2 = rect
        crop = image[y1:y2, x1:x2]
        bgr, mask = self.templates.get(name)
        if crop.shape[0] < bgr.shape[0] or crop.shape[1] < bgr.shape[1]:
            raise DetectionError(
                "search rect %r smaller than template %r" % (rect, name))
        if mask is None:
            result = cv2.matchTemplate(crop, bgr, cv2.TM_SQDIFF_NORMED)
        else:
            result = cv2.matchTemplate(crop, bgr, cv2.TM_SQDIFF_NORMED, mask=mask)
        min_val, _, min_loc, _ = cv2.minMaxLoc(result)
        return Match(float(min_val), x1 + min_loc[0], y1 + min_loc[1])

    def detect(self, image, np_charge_threshold=55.0):
        if image is None or image.shape[:2] != (NATIVE_HEIGHT, NATIVE_WIDTH):
            raise DetectionError("expected a %dx%d frame, got %r"
                                 % (NATIVE_WIDTH, NATIVE_HEIGHT,
                                    None if image is None else image.shape))

        attack = self._loc(image, "attack", ATTACK_RECT)
        attack_present = attack.score < self.compare

        cards = []
        for slot in range(CARD_SLOTS):
            rect = card_badge_rect(slot)
            scores = {}
            for colour in COLOURS:
                scores[colour] = self._loc(image, colour.lower(), rect)
            best_colour = min(scores, key=lambda key: scores[key].score)
            best = scores[best_colour]
            color = best_colour if best.score < self.select else None
            weak = self._loc(image, "weak", overlay_rect(slot))
            resist = self._loc(image, "resist", overlay_rect(slot))
            overlay = None
            if weak.score < self.select or resist.score < self.select:
                overlay = "weak" if weak.score <= resist.score else "resist"
            cards.append(CardDetection(slot, color, scores, best, weak, resist, overlay))

        gauge_means = []
        for servant_slot in range(3):
            x1, y1, x2, y2 = np_gauge_rect(servant_slot)
            gauge_means.append(float(image[y1:y2, x1:x2].mean()))
        np_available = [mean > float(np_charge_threshold) for mean in gauge_means]

        n_colors = sum(1 for card in cards if card.color)

        results = None
        if self.results_template is not None:
            matched = cv2.matchTemplate(image, self.results_template,
                                        cv2.TM_SQDIFF_NORMED)
            min_val, _, min_loc, _ = cv2.minMaxLoc(matched)
            results = Match(float(min_val), min_loc[0], min_loc[1])

        # Order matters: a 5/5 card screen is never the results display, and a
        # results display must never be classified ATTACK_READY (the bridge
        # would then tap Attack on it).  The results template is optional and
        # UNVALIDATED across sessions; without it the state can never appear.
        if n_colors == CARD_SLOTS:
            state = STATE_CARD_SELECTION
        elif results is not None and results.score < self.compare:
            state = STATE_RESULTS_DISPLAY
        elif attack_present and n_colors == 0:
            state = STATE_ATTACK_READY
        else:
            state = STATE_UNKNOWN
        detail = "attack=%.6f present=%s colors=%d/5" % (
            attack.score, str(attack_present).lower(), n_colors)
        if results is not None:
            detail += " results=%.6f" % results.score
        if state == STATE_UNKNOWN and 0 < n_colors < CARD_SLOTS:
            detail = partial_color_note(n_colors) + "; " + detail
        return FrameState(state, detail, attack, attack_present, cards,
                          gauge_means, np_available, results)
