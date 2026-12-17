#!/usr/bin/env python3
"""Antigravity Quota Sync Daemon for Ubuntu GNOME.

Fetches current Antigravity plan, model quota buckets, reset timestamps, and
AI credit overage settings from `agy usage --json` (with plain-text fallback)
and `~/.gemini/antigravity-cli/settings.json`, then writes an atomic JSON
snapshot for the GNOME Shell extension to watch.

Zero LLM tokens or plan quota are consumed by this script.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
CLI_SETTINGS_PATH = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"


def get_state_path() -> Path:
    """Return the canonical state.json path (prefers XDG_RUNTIME_DIR)."""
    override = os.environ.get("ANTIGRAVITY_QUOTA_STATE")
    if override:
        return Path(override)

    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir and os.path.isdir(runtime_dir):
        return Path(runtime_dir) / "antigravity-quota" / "state.json"

    cache_home = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache_home) / "antigravity-quota" / "state.json"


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
        prefix=".state.", suffix=".tmp", dir=str(path.parent)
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


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso_utc(ts: dt.datetime | None = None) -> str:
    value = (ts or now_utc()).astimezone(dt.timezone.utc)
    return value.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso_timestamp(raw: Any) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return iso_utc(parsed)
    except ValueError:
        return None


def compute_reset_seconds(
    reset_time: str | None, reset_in_seconds: Any, ref: dt.datetime
) -> int | None:
    if isinstance(reset_in_seconds, (int, float)) and reset_in_seconds >= 0:
        return int(reset_in_seconds)
    if reset_time:
        try:
            target = dt.datetime.fromisoformat(reset_time.replace("Z", "+00:00"))
            delta = int((target - ref).total_seconds())
            return max(0, delta)
        except ValueError:
            return None
    return None


def infer_window_type(bucket_id: str, label: str, reset_in_seconds: int | None) -> str:
    combined = f"{bucket_id} {label}".lower()
    if any(k in combined for k in ("5h", "5-hour", "5 hour", "five_hour", "five-hour", "short", "rolling")):
        return "five_hour"
    if any(k in combined for k in ("week", "7d", "weekly")):
        return "weekly"
    if any(k in combined for k in ("team", "workspace", "shared", "payg")):
        return "shared"
    if reset_in_seconds is not None:
        if reset_in_seconds <= 6 * 3600:
            return "five_hour"
        return "weekly"
    return "other"


def infer_group_category(bucket_id: str, label: str) -> str:
    combined = f"{bucket_id} {label}".lower()
    if any(k in combined for k in ("claude", "anthropic", "gpt", "openai", "partner", "third")):
        return "partner"
    if any(k in combined for k in ("gemini", "neon", "carbon", "hydrogen", "flash", "pro", "orchestrator")):
        return "gemini"
    return "other"


def humanize_bucket_label(bucket_id: str, raw_label: str | None = None) -> str:
    if raw_label and isinstance(raw_label, str) and raw_label.strip():
        return raw_label.strip()
    cleaned = re.sub(r"[_\-]+", " ", bucket_id).strip()
    if not cleaned:
        return "Model Quota"
    words = []
    for word in cleaned.split():
        low = word.lower()
        if low in ("gpt", "ai", "api", "payg"):
            words.append(low.upper())
        elif low == "5h":
            words.append("5-Hour")
        else:
            words.append(word.capitalize())
    return " ".join(words)


def classify_plan_kind(tier: str | None, account_type: str | None = None) -> str:
    combined = f"{tier or ''} {account_type or ''}".lower()
    if "enterprise" in combined:
        return "enterprise"
    if "payg" in combined or "pay-as-you-go" in combined or "pay as you go" in combined:
        return "workspace_payg" if "workspace" in combined else "gcp_payg"
    if "team" in combined or "workspace" in combined or "business" in combined:
        return "workspace_team"
    if "ultra" in combined:
        return "personal_ultra"
    if "pro" in combined:
        return "personal_pro"
    if "plus" in combined:
        return "personal_plus"
    if "free" in combined or "starter" in combined:
        return "personal_free"
    return "personal_pro"


def normalize_bucket_entry(
    bucket_id: str, item: dict[str, Any], ref: dt.datetime
) -> dict[str, Any]:
    raw_frac = item.get("remaining_fraction")
    if raw_frac is None:
        raw_frac = item.get("remainingFraction")
    if raw_frac is None and isinstance(item.get("remaining_percent"), (int, float)):
        raw_frac = float(item["remaining_percent"]) / 100.0
    if raw_frac is None and isinstance(item.get("remainingPercent"), (int, float)):
        raw_frac = float(item["remainingPercent"]) / 100.0
    if raw_frac is None and isinstance(item.get("used_fraction"), (int, float)):
        raw_frac = max(0.0, 1.0 - float(item["used_fraction"]))

    remaining_fraction: float | None = None
    if isinstance(raw_frac, (int, float)):
        val = float(raw_frac)
        if val > 1.0:
            val = val / 100.0
        remaining_fraction = max(0.0, min(1.0, val))

    remaining_amount = item.get("remaining_amount")
    if remaining_amount is None:
        remaining_amount = item.get("remainingAmount")

    reset_time = parse_iso_timestamp(
        item.get("reset_time") or item.get("resetTime") or item.get("resets_at") or item.get("resetsAt")
    )
    raw_reset_sec = item.get("reset_in_seconds")
    if raw_reset_sec is None:
        raw_reset_sec = item.get("resetInSeconds")

    reset_in_seconds = compute_reset_seconds(reset_time, raw_reset_sec, ref)
    if reset_time is None and reset_in_seconds is not None:
        reset_time = iso_utc(ref + dt.timedelta(seconds=reset_in_seconds))

    raw_label = item.get("label") or item.get("name") or item.get("model_group") or item.get("modelGroup")
    label = humanize_bucket_label(bucket_id, raw_label)
    models = item.get("models")
    if isinstance(models, list):
        models_str = " · ".join(str(m) for m in models if m)
    elif isinstance(models, str):
        models_str = models
    else:
        models_str = ""

    window = item.get("window") or item.get("limit_type") or item.get("limitType")
    if isinstance(window, str) and window.strip():
        window_type = infer_window_type(bucket_id, window, reset_in_seconds)
    else:
        window_type = infer_window_type(bucket_id, label, reset_in_seconds)

    return {
        "id": bucket_id,
        "label": label,
        "models": models_str,
        "category": infer_group_category(bucket_id, f"{label} {models_str}"),
        "window": window_type,
        "remaining_fraction": remaining_fraction,
        "remaining_percent": round(remaining_fraction * 100) if remaining_fraction is not None else None,
        "remaining_amount": remaining_amount,
        "reset_time": reset_time,
        "reset_in_seconds": reset_in_seconds,
        "disabled": bool(item.get("disabled", False)),
    }


def extract_buckets_from_json(raw: Any, ref: dt.datetime) -> list[dict[str, Any]]:
    """Support both map-shaped (statusLine) and list-shaped (agy usage --json) payloads."""
    buckets: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for idx, entry in enumerate(raw):
            if isinstance(entry, dict):
                bid = str(
                    entry.get("id")
                    or entry.get("bucket_id")
                    or entry.get("bucketId")
                    or entry.get("model_group")
                    or entry.get("modelGroup")
                    or f"bucket_{idx}"
                )
                buckets.append(normalize_bucket_entry(bid, entry, ref))
        return buckets

    if not isinstance(raw, dict):
        return buckets

    # Check common wrapper keys first
    for key in ("quotas", "quota", "buckets", "limits", "model_quotas", "modelQuotas"):
        sub = raw.get(key)
        if isinstance(sub, dict):
            # Nested { buckets: ... } or direct map of bucket_id -> object
            if any(isinstance(v, dict) for v in sub.values()):
                for bid, entry in sub.items():
                    if isinstance(entry, dict):
                        buckets.append(normalize_bucket_entry(str(bid), entry, ref))
                return buckets
            if isinstance(sub.get("buckets"), list):
                return extract_buckets_from_json(sub["buckets"], ref)
        elif isinstance(sub, list):
            return extract_buckets_from_json(sub, ref)

    return buckets


def parse_duration_to_seconds(text: str) -> int | None:
    total = 0
    matched = False
    for value, unit in re.findall(r"(\d+)\s*([dhms])", text.lower()):
        matched = True
        n = int(value)
        if unit == "d":
            total += n * 86400
        elif unit == "h":
            total += n * 3600
        elif unit == "m":
            total += n * 60
        elif unit == "s":
            total += n
    return total if matched else None


def parse_usage_text_fallback(text: str, ref: dt.datetime) -> list[dict[str, Any]]:
    """Best-effort parser when `agy usage` emits plain-text lines instead of JSON."""
    buckets: list[dict[str, Any]] = []
    for idx, line in enumerate(text.splitlines()):
        clean = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
        if not clean or clean.startswith(("-", "=", "─", "Model Group")):
            continue
        pct_match = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", clean)
        if not pct_match:
            continue
        pct = max(0.0, min(100.0, float(pct_match.group(1))))
        label_part = clean[: pct_match.start()].strip(" |:\t·-")
        if not label_part:
            label_part = f"Quota {idx + 1}"
        rest = clean[pct_match.end() :]
        reset_sec = parse_duration_to_seconds(rest)
        iso_match = re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?", rest)
        reset_time = parse_iso_timestamp(iso_match.group(0)) if iso_match else None
        if reset_time is None and reset_sec is not None:
            reset_time = iso_utc(ref + dt.timedelta(seconds=reset_sec))

        bid = re.sub(r"[^a-z0-9]+", "_", label_part.lower()).strip("_") or f"quota_{idx}"
        buckets.append(
            normalize_bucket_entry(
                bid,
                {
                    "label": label_part,
                    "remaining_fraction": pct / 100.0,
                    "reset_time": reset_time,
                    "reset_in_seconds": reset_sec,
                },
                ref,
            )
        )
    return buckets


def read_cli_settings(settings_path: Path = CLI_SETTINGS_PATH) -> dict[str, Any]:
    raw = read_json_file(settings_path)
    use_credits = raw.get("useG1Credits")
    if use_credits is None:
        use_credits = raw.get("useAiCredits")
    provider = raw.get("modelProvider")
    byok = bool(
        provider == "gemini"
        or os.environ.get("GEMINI_API_KEY")
        or raw.get("geminiApiKey")
    )
    return {
        "use_g1_credits": bool(use_credits) if isinstance(use_credits, bool) else None,
        "byok_active": byok,
        "model_provider": provider if isinstance(provider, str) else None,
    }


def set_overage_setting(enabled: bool, settings_path: Path = CLI_SETTINGS_PATH) -> bool:
    """Safely update `useG1Credits` in ~/.gemini/antigravity-cli/settings.json."""
    current = read_json_file(settings_path)
    current["useG1Credits"] = bool(enabled)
    atomic_write_json(settings_path, current)
    return True


def normalize_payload(
    raw_json: dict[str, Any] | list[Any] | None,
    source: str,
    cli_settings: dict[str, Any],
    previous_state: dict[str, Any] | None = None,
    raw_text: str | None = None,
    error_message: str | None = None,
    ref: dt.datetime | None = None,
) -> dict[str, Any]:
    ref_dt = ref or now_utc()
    prev = previous_state or {}
    raw_dict = raw_json if isinstance(raw_json, dict) else {}

    buckets = extract_buckets_from_json(raw_json, ref_dt)
    if not buckets and raw_text:
        buckets = parse_usage_text_fallback(raw_text, ref_dt)

    # Extract plan, account, credits, and estimated cost if provided
    account_obj = raw_dict.get("account") if isinstance(raw_dict.get("account"), dict) else {}
    plan_obj = raw_dict.get("plan") if isinstance(raw_dict.get("plan"), dict) else {}
    credits_obj = raw_dict.get("credits") if isinstance(raw_dict.get("credits"), dict) else {}
    cost_obj = raw_dict.get("cost") if isinstance(raw_dict.get("cost"), dict) else {}

    tier = (
        raw_dict.get("subscription_tier")
        or raw_dict.get("subscriptionTier")
        or plan_obj.get("name")
        or plan_obj.get("tier")
        or account_obj.get("subscription_tier")
        or prev.get("plan", {}).get("name")
    )
    email = (
        raw_dict.get("email")
        or account_obj.get("email")
        or prev.get("account", {}).get("email")
    )
    plan_kind = classify_plan_kind(tier, raw_dict.get("account_type") or account_obj.get("type"))

    # Preserve last known credits if not present in a partial statusLine update
    credit_balance = credits_obj.get("remaining")
    if credit_balance is None:
        credit_balance = credits_obj.get("balance")
    if credit_balance is None:
        credit_balance = raw_dict.get("ai_credits") or raw_dict.get("aiCredits")
    if credit_balance is None:
        credit_balance = prev.get("credits", {}).get("balance")

    overage_enabled = cli_settings.get("use_g1_credits")
    if overage_enabled is None:
        overage_enabled = credits_obj.get("overages_enabled")
    if overage_enabled is None:
        overage_enabled = prev.get("credits", {}).get("overages_enabled")

    status = "ok"
    if cli_settings.get("byok_active") and not buckets:
        status = "byok"
    elif error_message:
        status = "error" if not buckets else "stale"
    elif not buckets and plan_kind not in ("workspace_team", "workspace_payg", "gcp_payg", "enterprise"):
        status = "no_data"

    if not buckets and prev.get("buckets") and status == "error":
        buckets = prev["buckets"]
        status = "stale"

    return {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "source": source,
        "updated_at": iso_utc(ref_dt),
        "error": error_message,
        "account": {
            "email": email,
            "byok_active": bool(cli_settings.get("byok_active", False)),
        },
        "plan": {
            "name": tier or ("Antigravity" if status != "ok" else "Google AI Plan"),
            "kind": plan_kind,
            "is_workspace": plan_kind in ("workspace_team", "workspace_payg", "enterprise"),
            "is_payg": plan_kind in ("workspace_payg", "gcp_payg"),
        },
        "buckets": buckets,
        "credits": {
            "balance": credit_balance,
            "overages_enabled": overage_enabled,
        },
        "cost": {
            "total_usd": cost_obj.get("total_usd"),
            "subagent_usd": cost_obj.get("subagent_usd"),
            "estimated": bool(cost_obj.get("estimated", True)),
        }
        if cost_obj
        else prev.get("cost"),
        "agent_state": raw_dict.get("state") or raw_dict.get("agent_state") or "idle",
    }


def find_agy_binary() -> str | None:
    explicit = os.environ.get("AGY_BIN")
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit
    found = shutil.which("agy")
    if found:
        return found
    for candidate in (
        Path.home() / ".local" / "bin" / "agy",
        Path("/usr/local/bin/agy"),
        Path("/opt/antigravity/bin/agy"),
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def fetch_agy_usage(agy_bin: str, timeout_sec: int = 20) -> tuple[Any | None, str | None, str | None]:
    """Run `agy usage --json`, falling back to `agy usage` if `--json` is unsupported."""
    try:
        proc = subprocess.run(
            [agy_bin, "usage", "--json"],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, None, "Timed out running `agy usage --json`"
    except OSError as exc:
        return None, None, f"Failed to execute agy: {exc}"

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()

    if proc.returncode == 0 and stdout:
        try:
            return json.loads(stdout), stdout, None
        except json.JSONDecodeError:
            # Some versions may emit prefix lines before JSON or plain text
            json_start = min(
                [i for i in (stdout.find("{"), stdout.find("[")) if i != -1],
                default=-1,
            )
            if json_start != -1:
                try:
                    return json.loads(stdout[json_start:]), stdout, None
                except json.JSONDecodeError:
                    pass
            return None, stdout, None

    # Retry without --json if flag rejected
    if proc.returncode != 0 and any(k in stderr.lower() for k in ("unknown flag", "unexpected argument", "unrecognized")):
        try:
            proc2 = subprocess.run(
                [agy_bin, "usage"],
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
            if proc2.returncode == 0 and proc2.stdout.strip():
                return None, proc2.stdout.strip(), None
            stderr = (proc2.stderr or proc2.stdout or stderr).strip()
        except (subprocess.TimeoutExpired, OSError) as exc:
            return None, None, f"Fallback `agy usage` failed: {exc}"

    combined = stderr or stdout or f"`agy usage` exited with status {proc.returncode}"
    return None, None, combined[:240]


def _tail_jsonl_lines(path: Path, max_bytes: int = 65536) -> list[dict[str, Any]]:
    """Read the last `max_bytes` of a JSONL file and parse valid JSON objects."""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                fh.readline()  # discard partial first line
            raw = fh.read().decode("utf-8", errors="ignore")
    except OSError:
        return []

    records: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                records.append(obj)
        except json.JSONDecodeError:
            continue
    return records


def _env_from_gemini_dir(dir_name: str) -> tuple[str, str]:
    low = dir_name.lower()
    if "cli" in low:
        return "cli", "CLI"
    if "ide" in low:
        return "ide", "IDE"
    if "jetski" in low or "remote" in low:
        return "remote", "Remote"
    return "app", "App"


def _extract_step_from_transcript(records: list[dict[str, Any]]) -> tuple[str, list[dict[str, str]], dict[str, int] | None, str]:
    """Infer latest step title, checklist, progress, and status from transcript tail."""
    steps: list[dict[str, str]] = []
    focus = ""
    last_action = ""
    last_role = ""

    for rec in records:
        role = str(rec.get("role") or rec.get("type") or "").lower()
        if role:
            last_role = role

        # Scan nested tool calls in common transcript shapes
        calls: list[dict[str, Any]] = []
        for key in ("tool_calls", "toolCalls", "calls"):
            val = rec.get(key)
            if isinstance(val, list):
                calls.extend(c for c in val if isinstance(c, dict))
        if isinstance(rec.get("toolCall"), dict):
            calls.append(rec["toolCall"])
        if rec.get("name") and isinstance(rec.get("args"), dict):
            calls.append(rec)

        for call in calls:
            name = str(call.get("name") or call.get("toolName") or "").lower()
            args = call.get("args") if isinstance(call.get("args"), dict) else {}
            if name == "update_steps" and isinstance(args.get("steps"), list):
                steps = [
                    {
                        "title": str(s.get("title") or "").strip(),
                        "status": str(s.get("status") or "pending").strip().lower(),
                    }
                    for s in args["steps"]
                    if isinstance(s, dict) and s.get("title")
                ]
            elif name == "update_focus" and isinstance(args.get("focus"), str) and args["focus"].strip():
                focus = args["focus"].strip()
            else:
                act = args.get("toolAction") or args.get("toolSummary")
                if isinstance(act, str) and act.strip():
                    last_action = act.strip()

    step_progress: dict[str, int] | None = None
    active_step = ""
    if steps:
        done = sum(1 for s in steps if s.get("status") == "done")
        in_prog = [s for s in steps if s.get("status") == "in_progress"]
        step_progress = {"completed": done, "total": len(steps), "in_progress": len(in_prog)}
        if in_prog:
            active_step = in_prog[0]["title"]
        elif done == len(steps):
            return "Finished", steps, step_progress, "completed"

    current = last_action or active_step or focus or "Working…"
    status = "completed" if last_role in ("final", "turn_end", "stop") else "running"
    return current, steps, step_progress, status


def scan_local_transcripts(
    jobs_dir: Path,
    gemini_root: Path | None = None,
    active_window_sec: int = 180,
    ref: dt.datetime | None = None,
) -> list[dict[str, Any]]:
    """Passively discover recently-active Antigravity jobs across all ~/.gemini/* environments."""
    root = gemini_root or (Path.home() / ".gemini")
    if not root.is_dir():
        return []

    ref_dt = ref or now_utc()
    ref_ts = ref_dt.timestamp()
    discovered: list[dict[str, Any]] = []

    for env_dir in root.iterdir():
        brain_dir = env_dir / "brain"
        if not brain_dir.is_dir():
            continue
        env_id, env_label = _env_from_gemini_dir(env_dir.name)
        for transcript in brain_dir.glob("**/.system_generated/logs/transcript.jsonl"):
            try:
                mtime = transcript.stat().st_mtime
            except OSError:
                continue
            if (ref_ts - mtime) > active_window_sec:
                continue

            # Conversation ID is the directory immediately above `.system_generated`
            conv_id = transcript.parent.parent.parent.name
            safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", conv_id).strip("._")[:96] or "transcript"
            job_path = jobs_dir / f"{safe_name}.json"

            # Don't clobber fresher hook/statusline snapshots
            existing = read_json_file(job_path)
            if existing.get("source") in ("hook", "statusline"):
                try:
                    existing_ts = dt.datetime.fromisoformat(
                        str(existing.get("updated_at") or "").replace("Z", "+00:00")
                    ).timestamp()
                    if existing_ts >= mtime:
                        continue
                except ValueError:
                    pass

            records = _tail_jsonl_lines(transcript)
            current_step, steps, step_progress, status = _extract_step_from_transcript(records)
            record = {
                "schema_version": 1,
                "id": conv_id,
                "environment": env_id,
                "environment_label": env_label,
                "title": existing.get("title") or f"{env_label} session ({conv_id[:8]})",
                "workspace": existing.get("workspace") or "",
                "model": existing.get("model") or "",
                "status": status,
                "phase": "Working" if status == "running" else "Completed",
                "current_step": current_step,
                "steps": steps,
                "step_progress": step_progress,
                "active_subagents": existing.get("active_subagents") or 0,
                "started_at": existing.get("started_at") or iso_utc(dt.datetime.fromtimestamp(mtime, dt.timezone.utc)),
                "updated_at": iso_utc(dt.datetime.fromtimestamp(mtime, dt.timezone.utc)),
                "source": "transcript",
            }
            atomic_write_json(job_path, record)
            discovered.append(record)

    return discovered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync Antigravity quota and active jobs for Ubuntu GNOME widget.")
    parser.add_argument("--state-file", type=Path, default=None, help="Override state.json output path.")
    parser.add_argument(
        "--set-overage",
        choices=("on", "off"),
        default=None,
        help="Update useG1Credits in ~/.gemini/antigravity-cli/settings.json and refresh state.",
    )
    parser.add_argument("--scan-jobs-only", action="store_true", help="Only scan local transcripts for active jobs.")
    parser.add_argument("--print-path", action="store_true", help="Print state.json path and exit.")
    parser.add_argument("--quiet", action="store_true", help="Suppress stdout summary.")
    args = parser.parse_args(argv)

    state_path = args.state_file or get_state_path()
    jobs_dir = state_path.parent / "jobs"
    if args.print_path:
        print(state_path)
        return 0

    if args.scan_jobs_only:
        found = scan_local_transcripts(jobs_dir)
        if not args.quiet:
            print(f"Scanned local transcripts -> {len(found)} active job(s) in {jobs_dir}")
        return 0

    if args.set_overage is not None:
        set_overage_setting(args.set_overage == "on")

    cli_settings = read_cli_settings()
    prev_state = read_json_file(state_path)

    # Passively discover any local jobs across ~/.gemini/* environments
    try:
        scan_local_transcripts(jobs_dir)
    except Exception:
        pass

    agy_bin = find_agy_binary()
    if not agy_bin:
        state = normalize_payload(
            raw_json=None,
            source="agy_usage",
            cli_settings=cli_settings,
            previous_state=prev_state,
            error_message="Antigravity CLI (`agy`) not found in PATH. Install `agy` or enable Demo Mode in Preferences.",
        )
        atomic_write_json(state_path, state)
        if not args.quiet:
            print(f"Wrote {state_path} (agy not found)")
        return 0

    raw_json, raw_text, err = fetch_agy_usage(agy_bin)
    state = normalize_payload(
        raw_json=raw_json,
        source="agy_usage",
        cli_settings=cli_settings,
        previous_state=prev_state,
        raw_text=raw_text,
        error_message=err,
    )
    atomic_write_json(state_path, state)

    if not args.quiet:
        print(f"Synced {len(state['buckets'])} quota bucket(s) -> {state_path} (status={state['status']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
