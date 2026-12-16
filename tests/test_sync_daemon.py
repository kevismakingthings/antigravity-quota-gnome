"""Unit tests for antigravity-quota-sync.py and antigravity-statusline-bridge.py."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sync = load_module("antigravity_quota_sync", ROOT / "daemon" / "antigravity-quota-sync.py")
bridge = load_module("antigravity_statusline_bridge", ROOT / "daemon" / "antigravity-statusline-bridge.py")


class SyncDaemonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ref = dt.datetime(2026, 12, 16, 9, 30, 0, tzinfo=dt.timezone.utc)

    def test_normalize_statusline_map_payload(self) -> None:
        raw = {
            "application": "antigravity",
            "subscription_tier": "Google AI Pro",
            "email": "dev@gmail.com",
            "state": "working",
            "quota": {
                "gemini_5h": {
                    "remaining_fraction": 0.76,
                    "reset_time": "2026-12-16T12:44:00Z",
                    "reset_in_seconds": 11640,
                },
                "gemini_weekly": {
                    "remaining_fraction": 0.62,
                    "reset_time": "2026-12-21T08:00:00Z",
                },
                "claude_5h": {
                    "remaining_fraction": 0.84,
                    "reset_in_seconds": 14520,
                },
            },
            "cost": {"total_usd": 1.42, "subagent_usd": 0.35, "estimated": True},
        }
        res = sync.normalize_payload(
            raw_json=raw,
            source="statusline",
            cli_settings={"use_g1_credits": True, "byok_active": False},
            ref=self.ref,
        )
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["plan"]["name"], "Google AI Pro")
        self.assertFalse(res["plan"]["is_workspace"])
        self.assertEqual(res["account"]["email"], "dev@gmail.com")
        self.assertTrue(res["credits"]["overages_enabled"])
        self.assertEqual(len(res["buckets"]), 3)

        by_id = {b["id"]: b for b in res["buckets"]}
        self.assertEqual(by_id["gemini_5h"]["remaining_percent"], 76)
        self.assertEqual(by_id["gemini_5h"]["window"], "five_hour")
        self.assertEqual(by_id["gemini_5h"]["category"], "gemini")
        self.assertEqual(by_id["gemini_weekly"]["window"], "weekly")
        self.assertEqual(by_id["claude_5h"]["category"], "partner")
        self.assertEqual(by_id["claude_5h"]["reset_time"], "2026-12-16T13:32:00Z")

    def test_normalize_agy_usage_list_payload(self) -> None:
        raw = {
            "plan": {"name": "Google AI Ultra 20x"},
            "buckets": [
                {
                    "id": "gemini_pro_5h",
                    "model_group": "Gemini 4 Frontier",
                    "limit_type": "5-hour",
                    "remaining_percent": 92,
                    "reset_in_seconds": 16680,
                },
                {
                    "id": "partner_weekly",
                    "model_group": "Claude & GPT",
                    "limit_type": "weekly",
                    "remaining_percent": 88,
                    "reset_in_seconds": 511200,
                },
            ],
            "credits": {"remaining": 1240, "overages_enabled": True},
        }
        res = sync.normalize_payload(
            raw_json=raw,
            source="agy_usage",
            cli_settings={"use_g1_credits": None, "byok_active": False},
            ref=self.ref,
        )
        self.assertEqual(res["plan"]["kind"], "personal_ultra")
        self.assertEqual(res["credits"]["balance"], 1240)
        self.assertEqual(res["buckets"][0]["remaining_percent"], 92)
        self.assertEqual(res["buckets"][0]["window"], "five_hour")
        self.assertEqual(res["buckets"][1]["window"], "weekly")
        self.assertEqual(res["buckets"][1]["category"], "partner")

    def test_workspace_team_classification(self) -> None:
        raw = {
            "subscription_tier": "Team Premium",
            "email": "alex@acme.io",
            "buckets": [],
        }
        res = sync.normalize_payload(
            raw_json=raw,
            source="agy_usage",
            cli_settings={"use_g1_credits": None, "byok_active": False},
            ref=self.ref,
        )
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["plan"]["is_workspace"])
        self.assertFalse(res["plan"]["is_payg"])

    def test_byok_mode_detection(self) -> None:
        res = sync.normalize_payload(
            raw_json=None,
            source="agy_usage",
            cli_settings={"use_g1_credits": False, "byok_active": True},
            ref=self.ref,
        )
        self.assertEqual(res["status"], "byok")
        self.assertTrue(res["account"]["byok_active"])

    def test_plain_text_fallback_parser(self) -> None:
        sample = """
        Model Group            Remaining   Resets
        ------------------------------------------
        Gemini 4 (5-hour)      74%         in 2h 45m
        Partner Models (5h)    81%         in 3h 10m
        Weekly Limit           59%         in 4d 12h
        """
        buckets = sync.parse_usage_text_fallback(sample, self.ref)
        self.assertEqual(len(buckets), 3)
        self.assertEqual(buckets[0]["remaining_percent"], 74)
        self.assertEqual(buckets[0]["window"], "five_hour")
        self.assertEqual(buckets[0]["reset_in_seconds"], 2 * 3600 + 45 * 60)
        self.assertEqual(buckets[2]["window"], "weekly")

    def test_atomic_write_and_overage_setting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "settings.json"
            settings_file.write_text(json.dumps({"showThinking": True}), encoding="utf-8")

            sync.set_overage_setting(True, settings_path=settings_file)
            saved = json.loads(settings_file.read_text(encoding="utf-8"))
            self.assertTrue(saved["useG1Credits"])
            self.assertTrue(saved["showThinking"])

            sync.set_overage_setting(False, settings_path=settings_file)
            saved2 = json.loads(settings_file.read_text(encoding="utf-8"))
            self.assertFalse(saved2["useG1Credits"])

    def test_statusline_bridge_writes_atomic_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "state.json"
            payload = {
                "subscription_tier": "Google AI Pro",
                "email": "bridge@gmail.com",
                "quota": {
                    "gemini_5h": {"remaining_fraction": 0.48, "reset_in_seconds": 3600}
                },
            }
            out = bridge.process_stdin_payload(json.dumps(payload), state_path=state_file)
            self.assertIsNotNone(out)
            self.assertTrue(state_file.is_file())
            disk = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(disk["source"], "statusline")
            self.assertEqual(disk["buckets"][0]["remaining_percent"], 48)


if __name__ == "__main__":
    unittest.main()
