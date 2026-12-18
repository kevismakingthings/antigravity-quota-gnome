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
hook = load_module("antigravity_job_hook", ROOT / "daemon" / "antigravity-job-hook.py")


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

    def test_statusline_bridge_writes_quota_and_remote_cli_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "state.json"
            jobs_dir = Path(tmp) / "jobs"
            payload = {
                "subscription_tier": "Google AI Pro",
                "email": "bridge@gmail.com",
                "agent_state": "working",
                "remote": True,
                "project_name": "kbsp_studio",
                "conversation_id": "remote-conv-123",
                "subagents": [{"name": "research", "role": "Codebase Researcher", "status": "running"}],
                "quota": {
                    "gemini_5h": {"remaining_fraction": 0.48, "reset_in_seconds": 3600}
                },
            }
            out = bridge.process_stdin_payload(json.dumps(payload), state_path=state_file, jobs_dir=jobs_dir)
            self.assertIsNotNone(out)
            self.assertTrue(state_file.is_file())
            disk = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(disk["source"], "statusline")
            self.assertEqual(disk["buckets"][0]["remaining_percent"], 48)

            job_file = jobs_dir / "remote-conv-123.json"
            self.assertTrue(job_file.is_file())
            job = json.loads(job_file.read_text(encoding="utf-8"))
            self.assertEqual(job["environment"], "remote")
            self.assertEqual(job["environment_label"], "Remote CLI")
            self.assertEqual(job["status"], "running")
            self.assertEqual(job["active_subagents"], 1)

    def test_global_hook_tracks_steps_subagents_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jobs_dir = Path(tmp) / "jobs"
            base = {
                "conversationId": "conv-root-1",
                "rootConversationId": "conv-root-1",
                "transcriptPath": "/home/alex/.gemini/antigravity/brain/conv-root-1/.system_generated/logs/transcript.jsonl",
                "cwd": "/home/alex/projects/kbsp_studio",
                "modelName": "gemini-4-neon",
                "lastUserInput": "Add OAuth login flow",
            }

            # 1. update_steps
            rec1 = hook.process_hook_event(
                {
                    **base,
                    "hookEventName": "PreToolUse",
                    "stepIndex": 2,
                    "toolCall": {
                        "name": "update_steps",
                        "args": {
                            "steps": [
                                {"title": "Inspect auth middleware", "status": "done"},
                                {"title": "Implement OAuth callback", "status": "in_progress"},
                                {"title": "Run integration tests", "status": "pending"},
                            ]
                        },
                    },
                },
                jobs_dir=jobs_dir,
                ref=self.ref,
            )
            self.assertEqual(rec1["environment"], "app")
            self.assertEqual(rec1["current_step"], "Implement OAuth callback")
            self.assertEqual(rec1["step_progress"]["completed"], 1)
            self.assertEqual(rec1["step_progress"]["total"], 3)

            # 2. Subagent rolls up into root job without overwriting main step
            rec2 = hook.process_hook_event(
                {
                    **base,
                    "conversationId": "subagent-99",
                    "rootConversationId": "conv-root-1",
                    "hookEventName": "PreToolUse",
                    "toolCall": {"name": "read_file", "args": {"Path": "/tmp/foo.ts"}},
                },
                jobs_dir=jobs_dir,
                ref=self.ref,
            )
            self.assertEqual(rec2["active_subagents"], 1)
            self.assertEqual(rec2["current_step"], "Implement OAuth callback")

            # 3. ask_question marks job waiting
            rec3 = hook.process_hook_event(
                {
                    **base,
                    "hookEventName": "PreToolUse",
                    "toolCall": {"name": "ask_question", "args": {}},
                },
                jobs_dir=jobs_dir,
                ref=self.ref,
            )
            self.assertEqual(rec3["status"], "waiting")

            # 4. Stop marks job completed
            rec4 = hook.process_hook_event(
                {**base, "hookEventName": "Stop"},
                jobs_dir=jobs_dir,
                ref=self.ref,
            )
            self.assertEqual(rec4["status"], "completed")
            self.assertEqual(rec4["active_subagents"], 0)

    def test_environment_detection_across_surfaces(self) -> None:
        cases = [
            ("/home/u/.gemini/antigravity/brain/x/.system_generated/logs/transcript.jsonl", "app", "App"),
            ("/home/u/.gemini/antigravity-cli/brain/x/.system_generated/logs/transcript.jsonl", "cli", "CLI"),
            ("/home/u/.gemini/antigravity-ide/brain/x/.system_generated/logs/transcript.jsonl", "ide", "IDE"),
            ("/home/u/.gemini/jetski/brain/v1/x/.system_generated/logs/transcript.jsonl", "remote", "Remote"),
        ]
        for path, exp_env, exp_label in cases:
            env, label = hook.detect_environment({"transcriptPath": path})
            self.assertEqual(env, exp_env)
            self.assertEqual(label, exp_label)

    def test_passive_transcript_scanner_discovers_recent_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gemini_root = Path(tmp) / ".gemini"
            jobs_dir = Path(tmp) / "jobs"
            tpath = gemini_root / "antigravity-ide" / "brain" / "ide-conv-42" / ".system_generated" / "logs" / "transcript.jsonl"
            tpath.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                json.dumps({
                    "role": "assistant",
                    "toolCalls": [{
                        "name": "update_steps",
                        "args": {
                            "steps": [
                                {"title": "Parse schema", "status": "done"},
                                {"title": "Build UI widgets", "status": "in_progress"},
                            ]
                        },
                    }],
                }),
                json.dumps({
                    "role": "assistant",
                    "toolCall": {
                        "name": "run_command",
                        "args": {"toolAction": "Running unit tests"},
                    },
                }),
            ]
            tpath.write_text("\n".join(lines) + "\n", encoding="utf-8")

            found = sync.scan_local_transcripts(jobs_dir, gemini_root=gemini_root)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["environment"], "ide")
            self.assertEqual(found[0]["current_step"], "Running unit tests")
            self.assertEqual(found[0]["step_progress"]["total"], 2)

    def test_unwrap_agy_usage_json_envelope_with_claude_and_credits(self) -> None:
        envelope = {
            "conversation_id": "",
            "status": "SUCCESS",
            "response": (
                "Plan: Google AI Pro\n"
                "Model Group             Limit     Remaining    Resets\n"
                "-----------------------------------------------------------------\n"
                "Gemini 4 (Neon/Carbon)  5-hour    82%          in 3h 14m\n"
                "Gemini 4 (Neon/Carbon)  Weekly    39%          in 4d 23h\n"
                "Claude & GPT            5-hour    95%          in 4h 50m\n"
                "Claude & GPT            Weekly    64%          in 4d 23h\n"
                "Claude Credits          Weekly    120 credits  Dec 22, 11:06 PM\n"
                "AI Credits: 142 remaining\n"
            ),
        }
        raw_text = json.dumps(envelope)
        res = sync.normalize_payload(
            raw_json=envelope,
            source="agy_usage",
            cli_settings={"use_g1_credits": True, "byok_active": False},
            raw_text=raw_text,
            ref=self.ref,
        )
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["plan"]["name"], "Google AI Pro")
        self.assertEqual(res["credits"]["balance"], 142)
        self.assertEqual(len(res["buckets"]), 5)

        labels = [b["label"] for b in res["buckets"]]
        for lbl in labels:
            self.assertFalse(lbl.startswith("{"), f"Raw JSON leaked into label: {lbl}")
        self.assertIn("Gemini 4 (Neon/Carbon)", labels)
        self.assertIn("Claude & GPT", labels)
        self.assertIn("Claude Credits", labels)

        claude_credit_bucket = next(b for b in res["buckets"] if b["label"] == "Claude Credits")
        self.assertEqual(claude_credit_bucket["category"], "partner")
        self.assertEqual(claude_credit_bucket["remaining_amount"], "120 credits")

    def test_parse_conversations_list_output(self) -> None:
        sample = (
            "ID                                    SIZE      MODIFIED             STATUS  TITLE\n"
            "-------------------------------------------------------------------------------------------\n"
            "3c587aa5-f234-4b1e-9d04-3a1f8c2b9e41  81.3 MB   2026-12-17 23:10:05  active  Build GNOME extension\n"
            "9a11bb22-1111-2222-3333-444455556666  12.1 MB   2026-12-16 10:00:00  idle    Old chat\n"
        )
        rows = sync.parse_conversations_list_output(sample)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], "3c587aa5-f234-4b1e-9d04-3a1f8c2b9e41")
        self.assertEqual(rows[0]["status"], "running")
        self.assertEqual(rows[0]["title"], "Build GNOME extension")
        self.assertEqual(rows[1]["status"], "idle")


if __name__ == "__main__":
    unittest.main()
