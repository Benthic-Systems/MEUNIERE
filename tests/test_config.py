"""Unit tests for the config parser and validator."""

import json
import unittest
from pathlib import Path

from zerosail_driver import config as config_module
from zerosail_driver.config import ConfigError

REPO = Path(__file__).resolve().parent.parent


class ConfigTests(unittest.TestCase):

    def test_minimal_config_fills_defaults(self):
        cfg = config_module.validate_config(
            {"config_version": 1, "mode": "fixed-slot"})
        self.assertEqual(cfg["thresholds"], {"compare": 0.05, "select": 0.2})
        self.assertEqual(cfg["cards"]["slot_coords"],
                         [[130, 520], [320, 520], [510, 520]])
        self.assertEqual(cfg["cards"]["order"], [0, 1, 2])
        self.assertEqual(cfg["cards"]["attack_coord"], [915, 590])
        self.assertTrue(cfg["park_on_unknown"])
        self.assertEqual(cfg["np"]["charge_threshold"], 55.0)
        self.assertFalse(cfg["np"]["enabled"])
        self.assertFalse(cfg["consent"]["live_taps"])
        self.assertEqual(cfg["tap_delay_ms"], 200)
        self.assertEqual(cfg["pre_attack_settle_ms"], 1000)
        self.assertEqual(cfg["post_card_timeout_ms"], 45000)
        self.assertEqual(cfg["render_wait_ms"], 800)
        self.assertEqual(cfg["adb_timeout_ms"], 30000)
        self.assertEqual(cfg["results_dismiss"],
                         {"enabled": False, "template": None,
                          "coord": None, "max_taps": 1})

    def test_example_configs_load(self):
        for name in ("example-fixed-slot.json", "example-np-aware.json"):
            path = REPO / "config" / name
            cfg = config_module.load_config(str(path))
            self.assertEqual(cfg["screen"], {"width": 1024, "height": 768})
            self.assertEqual(cfg["tap_delay_ms"], 200)
            self.assertEqual(cfg["pre_attack_settle_ms"], 1000)
            self.assertEqual(cfg["post_card_timeout_ms"], 45000)
            self.assertEqual(cfg["render_wait_ms"], 800)
            self.assertEqual(cfg["results_dismiss"],
                             {"enabled": False, "template": None,
                              "coord": None, "max_taps": 1})
            if name == "example-np-aware.json":
                self.assertEqual(cfg["mode"], "np-aware")
                self.assertTrue(cfg["np"]["enabled"])

    def test_roundtrip_through_json(self):
        cfg = config_module.validate_config({
            "config_version": 1,
            "mode": "np-aware",
            "thresholds": {"compare": 0.04, "select": 0.15},
            "wave": {"source": "filename", "pattern": r"turn(?P<wave>\d+)"},
            "np": {"enabled": True, "servant_slot": 2, "wave": 3,
                   "card_coord": [700, 520]},
        })
        again = config_module.validate_config(
            json.loads(config_module.config_to_json(cfg)))
        self.assertEqual(cfg, again)

    def test_rejects_bad_documents(self):
        base = {"config_version": 1, "mode": "fixed-slot"}
        cases = [
            ({"mode": "fixed-slot"}, "config_version"),
            ({"config_version": 2, "mode": "fixed-slot"}, "config_version"),
            ({"config_version": 1}, "mode"),
            (dict(base, mode="adaptive"), "mode"),
            (dict(base, colour="red"), "colour"),
            (dict(base, thresholds={"compare": 0.3, "select": 0.2}), "thresholds"),
            (dict(base, thresholds={"compare": 0.0, "select": 0.2}), "thresholds"),
            (dict(base, screen={"width": 1280, "height": 720}), "screen"),
            (dict(base, cards={"slot_coords": [[130, 520]]}), "slot_coords"),
            (dict(base, cards={"slot_coords": [[130, 900], [1, 1], [2, 2]]}),
             "slot_coords[0]"),
            (dict(base, cards={"order": [0, 0, 1]}), "cards.order"),
            (dict(base, cards={"attack_coord": [2000, 10]}), "attack_coord"),
            (dict(base, wave={"source": "guess"}), "wave.source"),
            (dict(base, wave={"source": "filename", "pattern": r"\d+"}),
             "named group"),
            (dict(base, wave={"pattern": "("}), "regular expression"),
            (dict(base, np={"enabled": True}), "np.card_coord"),
            (dict(base, np={"servant_slot": 4}), "np.servant_slot"),
            (dict(base, np={"charge_threshold": 300}), "charge_threshold"),
            (dict(base, consent={"live_taps": True}), "consent.live_serial"),
            (dict(base, consent={"live_taps": True,
                                 "live_serial": "127.0.0.1:5554"}),
             "consent.live_serial"),
            (dict(base, park_on_unknown=False), "park_on_unknown"),
            (dict(base, tap_delay_ms=-1), "tap_delay_ms"),
            (dict(base, pre_attack_settle_ms=-1), "pre_attack_settle_ms"),
            (dict(base, pre_attack_settle_ms=True), "pre_attack_settle_ms"),
            (dict(base, post_card_timeout_ms=-1), "post_card_timeout_ms"),
            (dict(base, post_card_timeout_ms=True), "post_card_timeout_ms"),
            (dict(base, adb_timeout_ms=0), "adb_timeout_ms"),
            (dict(base, adb_timeout_ms=-1), "adb_timeout_ms"),
            (dict(base, adb_timeout_ms=True), "adb_timeout_ms"),
            (dict(base, adb_timeout_ms="30000"), "adb_timeout_ms"),
            (dict(base, results_dismiss={"enabled": 1}), "results_dismiss.enabled"),
            (dict(base, results_dismiss={"coord": [2000, 10]}), "results_dismiss.coord"),
            (dict(base, results_dismiss={"coord": "x"}), "results_dismiss.coord"),
            (dict(base, results_dismiss={"enabled": True}), "results_dismiss.template"),
            (dict(base, results_dismiss={"enabled": True, "template": None}),
             "results_dismiss.template"),
            (dict(base, results_dismiss={"enabled": True, "template": ""}),
             "results_dismiss.template"),
            (dict(base, results_dismiss={"enabled": True, "template": "   "}),
             "results_dismiss.template"),
            (dict(base, results_dismiss={"enabled": True, "template": "x.png"}),
             "results_dismiss.coord"),
            (dict(base, results_dismiss={"max_taps": -1}), "results_dismiss.max_taps"),
            (dict(base, results_dismiss={"template": 5}), "results_dismiss.template"),
            (dict(base, templates_dir=5), "templates_dir"),
        ]
        for document, needle in cases:
            with self.assertRaises(ConfigError, msg=repr(document)) as ctx:
                config_module.validate_config(document)
            messages = " | ".join(ctx.exception.messages)
            self.assertIn(needle, messages, msg=repr(document))

    def test_live_consent_with_pinned_serial_is_valid(self):
        cfg = config_module.validate_config({
            "config_version": 1, "mode": "fixed-slot",
            "consent": {"live_taps": True, "live_serial": "127.0.0.1:5556"},
        })
        self.assertTrue(cfg["consent"]["live_taps"])


if __name__ == "__main__":
    unittest.main()
