#!/usr/bin/env python3
"""Antigravity CLI `statusLine.command` Bridge for Ubuntu GNOME Widget.

Configure in ~/.gemini/antigravity-cli/settings.json:
  "statusLine": {
    "command": "~/.local/bin/antigravity-statusline-bridge",
    "enabled": true,
    "stack_with_default": true
  }

Reads the live JSON payload piped by `agy` to stdin, updates:
  1. The GNOME widget's quota `state.json` atomically
  2. The live CLI/Remote job entry in `jobs/` (capturing `agent_state`, active
     subagents, background tasks, and `--remote-agent` cloud sessions!)
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any


def _load_sibling_module(mod_name: str, filenames: list[str]):
    base_dirs = [
        Path(__file__).resolve().parent,
        Path.home() / ".local" / "share" / "antigravity-quota-gnome",
    ]
    for directory in base_dirs:
        for fname in filenames:
            path = directory / fname
            if path.is_file():
                spec = importlib.util.spec_from_file_location(mod_name, path)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    return mod
    return None


def _update_cli_job_from_statusline(
    payload: dict[str, Any],
    sync_mod: Any,
    jobs_dir: Path | None = None,
) -> dict[str, Any] | None:
    hook_mod = _load_sibling_module(
        "antigravity_job_hook",
        ["antigravity-job-hook.py", "antigravity-job-hook"],
    )
    if hook_mod is None:
        return None

    agent_state = str(payload.get("agent_state") or payload.get("state") or "idle").lower()
    cwd = str(payload.get("cwd") or payload.get("workspace") or os.getcwd() or "").strip()
    is_remote = bool(
        payload.get("remote")
        or payload.get("remote_agent")
        or payload.get("is_remote")
        or str(payload.get("mode") or "").lower() == "remote"
    )
    conv_id = str(
        payload.get("conversation_id")
        or payload.get("conversationId")
        or payload.get("session_id")
        or ""
    ).strip()

    if conv_id:
        job_id = conv_id
    else:
        digest = hashlib.sha1(f"{'remote' if is_remote else 'cli'}:{cwd}".encode("utf-8")).hexdigest()[:12]
        job_id = f"cli-{digest}"

    target_dir = hook_mod.get_jobs_dir(jobs_dir)
    job_path = target_dir / hook_mod.safe_job_filename(job_id)
    prev = hook_mod.read_json_file(job_path)

    subagents = payload.get("subagents") if isinstance(payload.get("subagents"), list) else []
    running_subagents = [s for s in subagents if isinstance(s, dict) and s.get("status") == "running"]
    bg_tasks = payload.get("background_tasks")
    bg_count = int(bg_tasks) if isinstance(bg_tasks, int) else 0
    needs_confirm = bool(payload.get("tool_confirmation") or payload.get("awaiting_confirmation"))

    is_active = agent_state in ("working", "tool_use", "reviewing", "authenticating", "initializing") or bool(running_subagents) or bg_count > 0

    # If idle and no previous job record exists, don't create noise
    if not is_active and not prev:
        return None

    state_labels = {
        "working": "Working on task…",
        "tool_use": "Executing tool…",
        "reviewing": "Waiting for approval",
        "authenticating": "Authenticating…",
        "initializing": "Initializing environment…",
        "error": "Encountered an error",
        "idle": "Finished",
    }

    if needs_confirm or agent_state == "reviewing":
        status = "waiting"
        phase = "Waiting for approval"
    elif agent_state == "error":
        status = "error"
        phase = "Error"
    elif is_active:
        status = "running"
        phase = "Working" if agent_state != "tool_use" else "Running tool"
    else:
        status = "completed"
        phase = "Completed"

    # Preserve richer hook step title if the hook updated this same conversation
    current_step = prev.get("current_step") if (prev.get("source") == "hook" and is_active) else ""
    if not current_step:
        if running_subagents:
            roles = ", ".join(str(s.get("role") or s.get("name") or "subagent") for s in running_subagents[:2])
            current_step = f"Running subagent: {roles}"
        elif bg_count > 0 and agent_state == "idle":
            current_step = f"{bg_count} background task{'s' if bg_count != 1 else ''} running"
        else:
            current_step = state_labels.get(agent_state, "Working…")

    project_name = str(payload.get("project_name") or payload.get("project") or "").strip()
    ws_name = project_name or (Path(cwd).name if cwd else "Antigravity CLI")
    model = ""
    raw_model = payload.get("model")
    if isinstance(raw_model, dict):
        model = str(raw_model.get("name") or raw_model.get("id") or "")
    elif isinstance(raw_model, str):
        model = raw_model

    now_iso = hook_mod.iso_utc()
    record = {
        "schema_version": 1,
        "id": job_id,
        "environment": "remote" if is_remote else "cli",
        "environment_label": "Remote CLI" if is_remote else "CLI",
        "title": prev.get("title") or ws_name,
        "workspace": cwd,
        "model": model or prev.get("model") or "",
        "status": status,
        "phase": phase,
        "focus": prev.get("focus") or "",
        "current_step": current_step,
        "steps": prev.get("steps") or [],
        "step_progress": prev.get("step_progress"),
        "step_index": prev.get("step_index"),
        "active_tool": prev.get("active_tool"),
        "active_subagents": max(len(running_subagents), int(prev.get("active_subagents") or 0) if is_active else 0),
        "background_tasks": bg_count,
        "started_at": prev.get("started_at") or now_iso,
        "updated_at": now_iso,
        "source": "statusline",
    }

    hook_mod.atomic_write_json(job_path, record)
    hook_mod.prune_old_jobs(target_dir)
    return record


def process_stdin_payload(
    raw_stdin: str,
    state_path: Path | None = None,
    jobs_dir: Path | None = None,
) -> dict[str, Any] | None:
    raw_stdin = raw_stdin.strip()
    if not raw_stdin:
        return None
    try:
        payload = json.loads(raw_stdin)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None

    sync = _load_sibling_module(
        "antigravity_quota_sync",
        ["antigravity-quota-sync.py", "antigravity-quota-sync"],
    )
    if sync is None:
        raise RuntimeError("Could not locate antigravity-quota-sync.py")

    target = state_path or sync.get_state_path()
    prev_state = sync.read_json_file(target)
    cli_settings = sync.read_cli_settings()

    normalized = sync.normalize_payload(
        raw_json=payload,
        source="statusline",
        cli_settings=cli_settings,
        previous_state=prev_state,
    )
    if not normalized["buckets"] and prev_state.get("buckets"):
        normalized["buckets"] = prev_state["buckets"]
        if normalized["status"] == "no_data":
            normalized["status"] = prev_state.get("status", "ok")

    sync.atomic_write_json(target, normalized)

    # Also update live CLI / Remote CLI job tracking
    resolved_jobs_dir = jobs_dir or (target.parent / "jobs")
    try:
        _update_cli_job_from_statusline(payload, sync, jobs_dir=resolved_jobs_dir)
    except Exception:
        pass

    return normalized


def main() -> int:
    try:
        raw = sys.stdin.read()
        process_stdin_payload(raw)
    except Exception:
        # Never fail the CLI statusLine command (30 consecutive errors disable it).
        pass

    chain_cmd = os.environ.get("ANTIGRAVITY_STATUSLINE_CHAIN")
    if chain_cmd:
        os.system(chain_cmd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
