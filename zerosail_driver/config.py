"""Configuration schema, defaults and validation for the MEUNIERE driver.

The driver config is a JSON document.  Unknown keys are rejected so a
typo cannot silently disable a gate.  All coordinates are in 1024x768
screenshot/guest space.
"""

import copy
import json
import re

from .constants import NATIVE_HEIGHT, NATIVE_WIDTH, PINNED_SERIAL

SCHEMA_VERSION = 1
MODES = ("fixed-slot", "np-aware")
WAVE_SOURCES = ("static", "filename", "increment_after_attack")

DEFAULT_CARD_SLOTS = ((130, 520), (320, 520), (510, 520))
DEFAULT_ATTACK = (915, 590)

DEFAULT_CONFIG = {
    "config_version": SCHEMA_VERSION,
    "mode": "fixed-slot",
    "screen": {"width": NATIVE_WIDTH, "height": NATIVE_HEIGHT},
    "thresholds": {"compare": 0.05, "select": 0.20},
    "cards": {
        "slot_coords": [list(p) for p in DEFAULT_CARD_SLOTS],
        "order": [0, 1, 2],
        "attack_coord": list(DEFAULT_ATTACK),
    },
    "wave": {"source": "static", "value": 1, "pattern": r"wave(?P<wave>\d+)"},
    "np": {
        "enabled": False,
        "servant_slot": 0,
        "wave": 1,
        "card_coord": None,
        "charge_threshold": 55.0,
    },
    "consent": {"live_taps": False, "live_serial": None},
    "park_on_unknown": True,
    # Post-pick confirmation gate.  Off by default because no validated
    # visual marker source exists.  When enabled, the post-card poll in
    # live.LiveSession requires a fresh 1st/2nd/3rd badge match on
    # cards.order before the Attack bridge; otherwise it parks with the
    # cards already sent once (never repeated).
    "marker_confirm": {"enabled": False},
    "results_dismiss": {
        "enabled": False,
        "template": None,
        "coord": None,
        "max_taps": 1,
    },
    "tap_delay_ms": 200,
    "pre_attack_settle_ms": 1000,
    "post_card_timeout_ms": 45000,
    "render_wait_ms": 800,
    "adb_timeout_ms": 30000,
    "templates_dir": None,
}


class ConfigError(ValueError):
    """Raised when a config document is invalid."""

    def __init__(self, messages):
        self.messages = list(messages)
        super().__init__("; ".join(self.messages))


def default_config():
    """Return a deep copy of the built-in defaults."""
    return copy.deepcopy(DEFAULT_CONFIG)


def _merge(defaults, override, path, errors):
    if isinstance(defaults, dict):
        if not isinstance(override, dict):
            errors.append("%s: expected object" % (path or "<root>"))
            return copy.deepcopy(defaults)
        merged = {}
        for key in override:
            child = "%s.%s" % (path, key) if path else key
            if key not in defaults:
                errors.append("%s: unknown key" % child)
            else:
                merged[key] = _merge(defaults[key], override[key], child, errors)
        for key in defaults:
            if key not in merged:
                merged[key] = copy.deepcopy(defaults[key])
        return merged
    return override


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_point(value):
    return (isinstance(value, (list, tuple)) and len(value) == 2
            and _is_int(value[0]) and _is_int(value[1]))


def _in_bounds(point):
    return 0 <= point[0] < NATIVE_WIDTH and 0 <= point[1] < NATIVE_HEIGHT


def validate_config(raw):
    """Validate a raw config document and return it with defaults filled."""
    if not isinstance(raw, dict):
        raise ConfigError(["config must be a JSON object"])
    errors = []
    if "config_version" not in raw:
        errors.append("config_version: required")
    elif (not _is_int(raw["config_version"])
          or raw["config_version"] != SCHEMA_VERSION):
        # Type-check first: JSON true compares equal to 1 in Python
        # (True == 1), and a float 1.0 would pass a bare == too.
        errors.append("config_version: expected %d" % SCHEMA_VERSION)
    if "mode" not in raw:
        errors.append("mode: required")
    merged = _merge(DEFAULT_CONFIG, raw, "", errors)
    if errors:
        raise ConfigError(errors)
    return _check(merged)


def _check(cfg):
    errors = []

    if cfg["mode"] not in MODES:
        errors.append("mode: expected one of %s" % (MODES,))

    screen = cfg["screen"]
    if screen["width"] != NATIVE_WIDTH or screen["height"] != NATIVE_HEIGHT:
        errors.append("screen: only the native %dx%d guest display is supported"
                      % (NATIVE_WIDTH, NATIVE_HEIGHT))

    thresholds = cfg["thresholds"]
    if not _is_number(thresholds["compare"]) or not _is_number(thresholds["select"]):
        errors.append("thresholds: compare and select must be numbers")
    elif not 0 < thresholds["compare"] <= thresholds["select"] <= 1:
        errors.append("thresholds: require 0 < compare <= select <= 1")

    cards = cfg["cards"]
    if not isinstance(cards["slot_coords"], list) or len(cards["slot_coords"]) != 3:
        errors.append("cards.slot_coords: expected exactly 3 points")
    else:
        for index, point in enumerate(cards["slot_coords"]):
            if not _is_point(point) or not _in_bounds(point):
                errors.append("cards.slot_coords[%d]: expected an in-bounds point" % index)
    if (not isinstance(cards["order"], list) or len(cards["order"]) != 3
            or not all(_is_int(i) for i in cards["order"])
            or sorted(cards["order"]) != [0, 1, 2]):
        errors.append("cards.order: expected a permutation of [0, 1, 2]")
    if not _is_point(cards["attack_coord"]) or not _in_bounds(cards["attack_coord"]):
        errors.append("cards.attack_coord: expected an in-bounds point")

    wave = cfg["wave"]
    if wave["source"] not in WAVE_SOURCES:
        errors.append("wave.source: expected one of %s" % (WAVE_SOURCES,))
    if not _is_int(wave["value"]) or wave["value"] < 1:
        errors.append("wave.value: expected an integer >= 1")
    if not isinstance(wave["pattern"], str):
        errors.append("wave.pattern: expected a string")
    else:
        try:
            compiled = re.compile(wave["pattern"])
        except re.error:
            errors.append("wave.pattern: not a valid regular expression")
        else:
            if "wave" not in compiled.groupindex:
                errors.append("wave.pattern: must contain a named group 'wave'")

    np_cfg = cfg["np"]
    if not isinstance(np_cfg["enabled"], bool):
        errors.append("np.enabled: expected a boolean")
    if not _is_int(np_cfg["servant_slot"]) or not 0 <= np_cfg["servant_slot"] <= 2:
        errors.append("np.servant_slot: expected an integer 0..2")
    if not _is_int(np_cfg["wave"]) or np_cfg["wave"] < 1:
        errors.append("np.wave: expected an integer >= 1")
    if np_cfg["card_coord"] is not None and (
            not _is_point(np_cfg["card_coord"]) or not _in_bounds(np_cfg["card_coord"])):
        errors.append("np.card_coord: expected null or an in-bounds point")
    if np_cfg["enabled"] and np_cfg["card_coord"] is None:
        errors.append("np.card_coord: required when np.enabled is true")
    if not _is_number(np_cfg["charge_threshold"]) or not 0 <= np_cfg["charge_threshold"] <= 255:
        errors.append("np.charge_threshold: expected a number in 0..255")

    consent = cfg["consent"]
    if not isinstance(consent["live_taps"], bool):
        errors.append("consent.live_taps: expected a boolean")
    if consent["live_taps"]:
        if consent["live_serial"] != PINNED_SERIAL:
            errors.append("consent.live_serial: must be %r when live_taps is true"
                          % PINNED_SERIAL)
    elif consent["live_serial"] is not None and consent["live_serial"] != PINNED_SERIAL:
        errors.append("consent.live_serial: must be null or %r" % PINNED_SERIAL)

    if cfg["park_on_unknown"] is not True:
        errors.append("park_on_unknown: must be true (v1 has no override)")

    marker = cfg["marker_confirm"]
    if not isinstance(marker["enabled"], bool):
        errors.append("marker_confirm.enabled: expected a boolean")

    dismiss = cfg["results_dismiss"]
    if not isinstance(dismiss["enabled"], bool):
        errors.append("results_dismiss.enabled: expected a boolean")
    if dismiss["template"] is not None and not isinstance(dismiss["template"], str):
        errors.append("results_dismiss.template: expected null or a path string")
    if dismiss["enabled"] and (
            not isinstance(dismiss["template"], str)
            or not dismiss["template"].strip()):
        errors.append(
            "results_dismiss.template: required non-empty path when "
            "results_dismiss.enabled is true")
    if dismiss["coord"] is not None and (
            not _is_point(dismiss["coord"]) or not _in_bounds(dismiss["coord"])):
        errors.append("results_dismiss.coord: expected null or an in-bounds point")
    if dismiss["enabled"] and dismiss["coord"] is None:
        errors.append(
            "results_dismiss.coord: required when results_dismiss.enabled is true")
    if not _is_int(dismiss["max_taps"]) or dismiss["max_taps"] < 0:
        errors.append("results_dismiss.max_taps: expected an integer >= 0")

    if not _is_int(cfg["tap_delay_ms"]) or cfg["tap_delay_ms"] < 0:
        errors.append("tap_delay_ms: expected an integer >= 0")

    if not _is_int(cfg["pre_attack_settle_ms"]) or cfg["pre_attack_settle_ms"] < 0:
        errors.append("pre_attack_settle_ms: expected an integer >= 0")

    if not _is_int(cfg["post_card_timeout_ms"]) or cfg["post_card_timeout_ms"] < 0:
        errors.append("post_card_timeout_ms: expected an integer >= 0")

    if not _is_int(cfg["render_wait_ms"]) or cfg["render_wait_ms"] < 0:
        errors.append("render_wait_ms: expected an integer >= 0")
    if not _is_int(cfg["adb_timeout_ms"]) or cfg["adb_timeout_ms"] < 1:
        errors.append("adb_timeout_ms: expected an integer >= 1")

    if cfg["templates_dir"] is not None and not isinstance(cfg["templates_dir"], str):
        errors.append("templates_dir: expected null or a path string")

    if errors:
        raise ConfigError(errors)
    return cfg


def load_config(path):
    """Read and validate a config file."""
    with open(path, "r", encoding="utf-8") as handle:
        raw = json.load(handle)
    return validate_config(raw)


def config_to_json(cfg):
    """Serialise a config back to a stable JSON string."""
    return json.dumps(cfg, indent=2, sort_keys=True) + "\n"
