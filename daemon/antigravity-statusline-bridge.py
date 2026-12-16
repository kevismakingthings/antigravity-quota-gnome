#!/usr/bin/env python3
"""Antigravity CLI `statusLine.command` Bridge for Ubuntu GNOME Widget.

Configure in ~/.gemini/antigravity-cli/settings.json:
  "statusLine": {
    "command": "~/.local/bin/antigravity-statusline-bridge",
    "enabled": true,
    "stack_with_default": true
  }

Reads the live JSON payload piped by `agy` to stdin, updates the GNOME widget's
state.json atomically (zero LLM usage, <30ms runtime), and prints a clean
minimal status line (or empty output when stacked with default).
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any


def _load_sync_module():
    candidates = [
        Path(__file__).resolve().parent / "antigravity-quota-sync.py",
        Path(__file__).resolve().parent / "antigravity-quota-sync",
        Path.home() / ".local" / "share" / "antigravity-quota-gnome" / "antigravity-quota-sync.py",
    ]
    for path in candidates:
        if path.is_file():
            spec = importlib.util.spec_from_file_location("antigravity_quota_sync", path)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
    raise RuntimeError("Could not locate antigravity-quota-sync.py")


def process_stdin_payload(raw_stdin: str, state_path: Path | None = None) -> dict[str, Any] | None:
    raw_stdin = raw_stdin.strip()
    if not raw_stdin:
        return None
    try:
        payload = json.loads(raw_stdin)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None

    sync = _load_sync_module()
    target = state_path or sync.get_state_path()
    prev_state = sync.read_json_file(target)
    cli_settings = sync.read_cli_settings()

    normalized = sync.normalize_payload(
        raw_json=payload,
        source="statusline",
        cli_settings=cli_settings,
        previous_state=prev_state,
    )
    # Only overwrite buckets if the statusLine payload included quota data;
    # otherwise preserve the richer `agy usage` buckets while updating agent_state/email/cost.
    if not normalized["buckets"] and prev_state.get("buckets"):
        normalized["buckets"] = prev_state["buckets"]
        if normalized["status"] == "no_data":
            normalized["status"] = prev_state.get("status", "ok")

    sync.atomic_write_json(target, normalized)
    return normalized


def main() -> int:
    try:
        raw = sys.stdin.read()
        process_stdin_payload(raw)
    except Exception:
        # Never fail the CLI statusLine command (30 consecutive errors disable it).
        pass

    # Optional: pass through a user's existing custom statusLine command if configured
    chain_cmd = os.environ.get("ANTIGRAVITY_STATUSLINE_CHAIN")
    if chain_cmd:
        os.system(chain_cmd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
