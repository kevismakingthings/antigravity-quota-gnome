#!/usr/bin/env python3
"""Antigravity Global Lifecycle Hook Reporter for Ubuntu GNOME Widget.

Installed in ~/.gemini/config/hooks.json so EVERY Antigravity environment on
the machine (Antigravity App, Antigravity CLI, Antigravity IDE, and ACP IDE
extensions such as VS Code / JetBrains / Android Studio / Zed) streams live
job and step state to `$XDG_RUNTIME_DIR/antigravity-quota/jobs/`.

Design guarantees:
- Pure Python 3 stdlib only, < 20ms execution time.
- Always exits 0 and prints `{}` to stdout (never blocks or modifies any agent).
- Atomic file writes (`os.replace`) so GNOME's Gio.FileMonitor never reads partial JSON.
- Rolls subagents up into their parent `rootConversationId` job automatically.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

STALE_JOB_SECONDS = 600          # Auto-expire orphaned running jobs after 10m of silence
COMPLETED_PRUNE_SECONDS = 120    # Remove finished job files after 2m


def get_jobs_dir(override: Path | None = None) -> Path:
    if override is not None:
        return override
    env_override = os.environ.get("ANTIGRAVITY_QUOTA_JOBS_DIR")
    if env_override:
        return Path(env_override)
    state_override = os.environ.get("ANTIGRAVITY_QUOTA_STATE")
    if state_override:
        return Path(state_override).parent / "jobs"

    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir and os.path.isdir(runtime_dir):
        return Path(runtime_dir) / "antigravity-quota" / "jobs"

    cache_home = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache_home) / "antigravity-quota" / "jobs"


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso_utc(ts: dt.datetime | None = None) -> str:
    value = (ts or now_utc()).astimezone(dt.timezone.utc)
    return value.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def safe_job_filename(job_id: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", job_id).strip("._")
    if not cleaned:
        cleaned = "unknown"
    return f"{cleaned[:96]}.json"


def read_json_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".job.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def detect_environment(payload: dict[str, Any]) -> tuple[str, str]:
    """Identify which Antigravity environment emitted the hook event."""
    hints = " ".join(
        str(payload.get(k) or "")
        for k in ("transcriptPath", "artifactDirectoryPath", "environment", "surface", "source")
    ).lower()

    if "antigravity-cli" in hints or "/cli/" in hints:
        if "remote" in hints:
            return "remote", "Remote CLI"
        return "cli", "CLI"
    if "antigravity-ide" in hints:
        return "ide", "IDE"
    if "jetski" in hints or "remote_agent" in hints or "remote-agent" in hints:
        return "remote", "Remote"
    if any(k in hints for k in ("jetbrains", "vscode", "android-studio", "zed", "acp")):
        return "acp", "IDE Ext"
    if "/.gemini/antigravity/" in hints or "\\.gemini\\antigravity\\" in hints:
        return "app", "App"
    if "remote" in hints:
        return "remote", "Remote"
    return "app", "Antigravity"


def summarize_workspace(payload: dict[str, Any], prev: dict[str, Any]) -> tuple[str, str]:
    """Return (workspace_path, concise_job_title)."""
    cwd = str(payload.get("cwd") or "").strip()
    ws_paths = payload.get("workspacePaths")
    workspace = cwd
    if not workspace and isinstance(ws_paths, list) and ws_paths:
        workspace = str(ws_paths[0] or "").strip()
    if not workspace:
        workspace = str(prev.get("workspace") or "")

    last_input = str(payload.get("lastUserInput") or "").strip()
    last_input = re.sub(r"\s+", " ", last_input)

    ws_name = Path(workspace).name if workspace else ""
    if ws_name and last_input:
        snippet = last_input[:52] + ("…" if len(last_input) > 52 else "")
        title = f"{ws_name} — {snippet}"
    elif ws_name:
        title = ws_name
    elif last_input:
        title = last_input[:64] + ("…" if len(last_input) > 64 else "")
    else:
        title = str(prev.get("title") or "Antigravity Job")

    return workspace, title


def describe_tool_action(tool_name: str, args: dict[str, Any]) -> str:
    """Turn a tool call into a crisp, human-readable current step label."""
    if not isinstance(args, dict):
        args = {}

    # Highest priority: explicit Antigravity toolAction / toolSummary metadata
    for key in ("toolAction", "toolSummary"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()

    name = (tool_name or "").strip()
    low = name.lower()

    if low == "update_focus":
        focus = args.get("focus")
        if isinstance(focus, str) and focus.strip():
            return focus.strip()

    if low == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or "").strip()
        if cmd:
            short = re.sub(r"\s+", " ", cmd)[:48]
            return f"Running `{short}{'…' if len(cmd) > 48 else ''}`"
        return "Running shell command"

    if low in ("read_file", "view_file"):
        p = str(args.get("Path") or args.get("AbsolutePath") or "")
        return f"Reading {Path(p).name}" if p else "Reading file"

    if low in ("write_file", "write_to_file"):
        p = str(args.get("Path") or args.get("TargetFile") or "")
        return f"Writing {Path(p).name}" if p else "Writing file"

    if low in ("edit_file", "replace_file_content", "multi_replace_file_content"):
        p = str(args.get("Path") or args.get("TargetFile") or "")
        return f"Editing {Path(p).name}" if p else "Editing file"

    if low in ("google_search", "search_web"):
        return "Searching the web"

    if low in ("invoke_subagent", "swarm"):
        return "Coordinating subagents"

    if low.startswith("browser_") or "browser" in low:
        return "Interacting with browser"

    if low == "ask_question":
        return "Waiting for your input"

    if not name:
        return "Working…"
    pretty = re.sub(r"[_-]+", " ", name).strip().capitalize()
    return f"Running {pretty}"


def extract_steps_update(tool_name: str, args: dict[str, Any]) -> list[dict[str, str]] | None:
    if (tool_name or "").lower() != "update_steps" or not isinstance(args, dict):
        return None
    raw_steps = args.get("steps")
    if not isinstance(raw_steps, list):
        return None
    cleaned: list[dict[str, str]] = []
    for item in raw_steps:
        if isinstance(item, dict) and item.get("title"):
            cleaned.append({
                "title": str(item["title"]).strip(),
                "status": str(item.get("status") or "pending").strip().lower(),
            })
    return cleaned


def compute_step_progress(steps: list[dict[str, str]]) -> tuple[dict[str, int] | None, str | None]:
    if not steps:
        return None, None
    done = sum(1 for s in steps if s.get("status") == "done")
    in_prog = [s for s in steps if s.get("status") == "in_progress"]
    progress = {
        "completed": done,
        "total": len(steps),
        "in_progress": len(in_prog),
    }
    active_title = in_prog[0]["title"] if in_prog else None
    return progress, active_title


def prune_old_jobs(jobs_dir: Path, now_ts: float | None = None) -> None:
    """Remove expired completed or long-orphaned job files."""
    if not jobs_dir.is_dir():
        return
    ref_ts = now_ts if now_ts is not None else time.time()
    for entry in jobs_dir.glob("*.json"):
        try:
            age = ref_ts - entry.stat().st_mtime
            if age <= COMPLETED_PRUNE_SECONDS:
                continue
            data = read_json_file(entry)
            status = str(data.get("status") or "")
            if status in ("completed", "idle", "error") and age > COMPLETED_PRUNE_SECONDS:
                entry.unlink(missing_ok=True)
            elif age > STALE_JOB_SECONDS:
                entry.unlink(missing_ok=True)
        except OSError:
            pass


def process_hook_event(
    payload: dict[str, Any],
    jobs_dir: Path | None = None,
    ref: dt.datetime | None = None,
) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None

    ref_dt = ref or now_utc()
    target_dir = get_jobs_dir(jobs_dir)

    conv_id = str(payload.get("conversationId") or "").strip()
    root_id = str(payload.get("rootConversationId") or conv_id).strip()
    if not root_id:
        return None

    is_subagent = bool(conv_id and root_id and conv_id != root_id)
    event = str(payload.get("hookEventName") or "").strip()
    job_path = target_dir / safe_job_filename(root_id)
    prev = read_json_file(job_path)

    env_id, env_label = detect_environment(payload)
    if prev.get("environment") and env_id == "app" and not payload.get("transcriptPath"):
        env_id = str(prev["environment"])
        env_label = str(prev.get("environment_label") or env_label)

    workspace, title = summarize_workspace(payload, prev)
    model = str(payload.get("modelName") or prev.get("model") or "").strip()

    steps: list[dict[str, str]] = list(prev.get("steps") or [])
    focus = str(prev.get("focus") or "")
    current_step = str(prev.get("current_step") or "")
    active_tool = prev.get("active_tool")
    status = str(prev.get("status") or "running")
    phase = str(prev.get("phase") or "Working")
    step_index = payload.get("stepIndex")
    if not isinstance(step_index, int):
        step_index = prev.get("step_index")

    subagents = set(prev.get("active_subagent_ids") or [])
    if is_subagent:
        if event == "Stop":
            subagents.discard(conv_id)
        else:
            subagents.add(conv_id)

    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    tool_name = str(tool_call.get("name") or "")
    tool_args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}

    if event == "SessionStart":
        status = "running"
        phase = "Starting"
        if not current_step:
            current_step = "Initializing session"

    elif event == "PreInvocation":
        status = "running"
        phase = "Thinking"
        if not current_step:
            current_step = focus or "Planning next step…"

    elif event == "PreToolUse":
        status = "running"
        active_tool = tool_name or active_tool
        new_steps = extract_steps_update(tool_name, tool_args)
        if new_steps is not None:
            steps = new_steps
            _, active_step_title = compute_step_progress(steps)
            if active_step_title:
                current_step = active_step_title
                phase = "Working"
        elif tool_name.lower() == "update_focus":
            new_focus = str(tool_args.get("focus") or "").strip()
            if new_focus:
                focus = new_focus
                current_step = new_focus
                phase = "Working"
        elif tool_name.lower() == "ask_question":
            status = "waiting"
            phase = "Waiting for input"
            current_step = "Waiting for your answer"
        else:
            phase = "Running tool"
            action = describe_tool_action(tool_name, tool_args)
            if not is_subagent:
                current_step = action
            elif not current_step:
                current_step = action

    elif event == "PostToolUse":
        err_msg = str(payload.get("error") or "").strip()
        if err_msg and not is_subagent:
            phase = "Recovering from error"
        else:
            phase = "Processing result"
        active_tool = None
        # Restore checklist step or focus after a short tool finishes
        _, active_step_title = compute_step_progress(steps)
        if active_step_title:
            current_step = active_step_title
        elif focus:
            current_step = focus

    elif event == "PostInvocation":
        if status != "waiting":
            phase = "Responding"

    elif event == "Stop":
        if is_subagent:
            # Subagent finished, root job may still be running
            pass
        else:
            status = "completed"
            phase = "Completed"
            active_tool = None
            subagents.clear()
            if steps:
                steps = [
                    {**s, "status": "done" if s.get("status") == "in_progress" else s.get("status")}
                    for s in steps
                ]
            current_step = "Finished"

    step_progress, active_checklist_title = compute_step_progress(steps)
    # Prefer checklist title if no more specific active tool step is running
    if status == "running" and active_checklist_title and not active_tool:
        current_step = active_checklist_title

    record = {
        "schema_version": 1,
        "id": root_id,
        "environment": env_id,
        "environment_label": env_label,
        "title": title,
        "workspace": workspace,
        "model": model,
        "status": status,
        "phase": phase,
        "focus": focus,
        "current_step": current_step or "Working…",
        "steps": steps,
        "step_progress": step_progress,
        "step_index": step_index,
        "active_tool": active_tool,
        "active_subagent_ids": sorted(subagents),
        "active_subagents": len(subagents),
        "started_at": prev.get("started_at") or iso_utc(ref_dt),
        "updated_at": iso_utc(ref_dt),
        "source": "hook",
    }

    atomic_write_json(job_path, record)
    prune_old_jobs(target_dir, now_ts=ref_dt.timestamp())
    return record


def main() -> int:
    try:
        raw = sys.stdin.read()
        if raw and raw.strip():
            payload = json.loads(raw)
            if isinstance(payload, dict):
                process_hook_event(payload)
    except Exception:
        # Never block or fail an Antigravity agent hook
        pass

    # Always return empty valid JSON decision so agent execution proceeds untouched
    sys.stdout.write("{}\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
