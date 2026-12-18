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


def unwrap_cli_envelope(raw: Any) -> tuple[Any, str | None, str | None]:
    """Unwrap `agy usage --json` / `agy -p "/usage" --output-format json` envelopes.

    Antigravity CLI returns `{"conversation_id": "", "status": "SUCCESS", "response": "..."}`.
    Returns `(structured_json_or_raw, unwrapped_text, envelope_error)`.
    """
    if not isinstance(raw, dict):
        return raw, None, None

    status = str(raw.get("status") or "").upper()
    envelope_err = raw.get("error")
    if status in ("ERROR", "FAILED", "FAILURE"):
        msg = envelope_err if isinstance(envelope_err, str) else (
            json.dumps(envelope_err) if envelope_err else str(raw.get("response") or "CLI command failed")
        )
        return raw, None, msg[:240]

    for key in ("response", "result", "output", "text", "message", "content"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            stripped = val.strip()
            if stripped.startswith("{") or stripped.startswith("["):
                try:
                    inner = json.loads(stripped)
                    return inner, stripped, None
                except json.JSONDecodeError:
                    pass
            return raw, val, None

    return raw, None, None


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
    for value, unit in re.findall(r"(\d+)\s*(days?|d\b|hours?|hrs?|hr\b|h\b|minutes?|mins?|min\b|m\b|seconds?|secs?|sec\b|s\b)", text.lower()):
        matched = True
        n = int(value)
        if unit.startswith("d"):
            total += n * 86400
        elif unit.startswith("h"):
            total += n * 3600
        elif unit.startswith("m"):
            total += n * 60
        elif unit.startswith("s"):
            total += n
    return total if matched else None


def parse_human_reset_time(text: str, ref: dt.datetime) -> tuple[str | None, int | None]:
    """Extract ISO timestamp, relative duration, or human date/time from a reset fragment."""
    # 1. Explicit ISO timestamp
    iso_match = re.search(
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?",
        text,
    )
    if iso_match:
        iso_str = parse_iso_timestamp(iso_match.group(0))
        sec = compute_reset_seconds(iso_str, None, ref)
        return iso_str, sec

    # 2. Relative duration (e.g. "in 4d 23h", "3h 14m", "42m")
    sec = parse_duration_to_seconds(text)
    if sec is not None:
        return iso_utc(ref + dt.timedelta(seconds=sec)), sec

    # 3. Human month-day + time (e.g. "Dec 22, 11:06 PM" or "Tue, Dec 22 23:06")
    month_match = re.search(
        r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?:,?\s+(\d{4}))?(?:[\s,·at]+(\d{1,2}:\d{2}(?:\s*[AP]M)?))?",
        text,
        re.IGNORECASE,
    )
    if month_match:
        mon_abbr = month_match.group(1)[:3].title()
        day = int(month_match.group(2))
        year = int(month_match.group(3)) if month_match.group(3) else ref.year
        time_str = (month_match.group(4) or "00:00").strip().upper()
        for fmt in ("%b %d %Y %I:%M %p", "%b %d %Y %I:%M%p", "%b %d %Y %H:%M"):
            try:
                local_tz = dt.datetime.now().astimezone().tzinfo or dt.timezone.utc
                parsed = dt.datetime.strptime(f"{mon_abbr} {day} {year} {time_str}", fmt).replace(tzinfo=local_tz)
                # Handle year rollover (e.g. Dec 30 -> Jan 4)
                if not month_match.group(3) and (parsed.astimezone(dt.timezone.utc) - ref).total_seconds() < -86400:
                    parsed = parsed.replace(year=year + 1)
                iso_str = iso_utc(parsed)
                return iso_str, compute_reset_seconds(iso_str, None, ref)
            except ValueError:
                continue

    return None, None


def _clean_group_and_window(raw_label: str, fallback_group: str = "") -> tuple[str, str | None]:
    """Separate model group name from window hint (5-hour / weekly) cleanly."""
    text = re.sub(r"[*_`]+", "", raw_label).strip(" |-–—:•·\t")
    window_hint: str | None = None

    window_patterns = [
        (r"\b(?:5[\s-]?hours?|five[\s-]?hours?|5h)\b(?:\s*(?:limit|window|quota|cap))?", "5-hour"),
        (r"\b(?:weekly|7[\s-]?days?|7d)\b(?:\s*(?:limit|window|quota|cap))?", "weekly"),
        (r"\b(?:daily|24[\s-]?hours?|24h)\b(?:\s*(?:limit|window|quota|cap))?", "daily"),
    ]
    cleaned = text
    for pat, wtype in window_patterns:
        if re.search(pat, cleaned, re.IGNORECASE):
            window_hint = wtype
            cleaned = re.sub(pat, "", cleaned, flags=re.IGNORECASE)

    # Clean leftover empty parens/separators
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" |-–—:•·,/\t")

    if not cleaned or cleaned.lower() in ("limit", "quota", "window", "baseline", "remaining"):
        cleaned = fallback_group or (text or "Model Quota")

    return cleaned, window_hint


def _is_heading_line(clean: str) -> bool:
    low = clean.lower()
    if any(k in low for k in ("model group", "remaining", "resets", "status", "limit type")):
        if "|" in clean or "\t" in clean or "  " in clean:
            return False
    return any(
        k in low
        for k in (
            "gemini",
            "claude",
            "anthropic",
            "gpt",
            "openai",
            "partner",
            "third-party",
            "third party",
            "neon",
            "carbon",
            "hydrogen",
        )
    )


def parse_usage_text_rich(text: str, ref: dt.datetime) -> dict[str, Any]:
    """Parse multi-line `agy usage` / `/usage` text into structured buckets + metadata."""
    buckets: list[dict[str, Any]] = []
    plan_name: str | None = None
    email: str | None = None
    credit_balance: int | float | None = None
    current_group = ""

    for idx, raw_line in enumerate(text.splitlines()):
        clean = re.sub(r"\x1b\[[0-9;]*m", "", raw_line).strip()
        if not clean:
            continue
        # Never treat raw JSON lines or table borders/headers as quota rows
        if clean.startswith("{") or clean.startswith("["):
            continue
        if re.fullmatch(r"[\s|\-=─━┌┐└┘├┤┬┴┼:+]+", clean):
            continue

        stripped_md = re.sub(r"[*_`]+", "", clean).strip()
        low = stripped_md.lower()

        # Skip header rows (e.g. "Model Group   Limit   Remaining   Resets")
        if ("model" in low or "group" in low) and ("remaining" in low or "limit" in low) and not re.search(r"\d", low):
            continue

        # Capture Plan / Tier / Email metadata lines if present
        plan_m = re.match(r"^(?:plan|tier|subscription)\s*[:\-]\s*(.+)$", stripped_md, re.IGNORECASE)
        if plan_m and not re.search(r"\d+\s*%", plan_m.group(1)):
            plan_name = plan_m.group(1).strip()
            continue

        email_m = re.search(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", stripped_md)
        if email_m and ("account" in low or "email" in low or "signed in" in low or low == email_m.group(0).lower()):
            email = email_m.group(0)
            continue

        # Capture AI Credits balance lines (e.g. "AI Credits: 142", "Credits remaining: 86")
        if "credit" in low and "%" not in stripped_md and not any(m in low for m in ("claude", "gemini", "gpt")):
            num_m = re.search(r"(\d+(?:,\d{3})*(?:\.\d+)?)", stripped_md)
            if num_m:
                val_str = num_m.group(1).replace(",", "")
                credit_balance = float(val_str) if "." in val_str else int(val_str)
            continue

        # Try matching percentage OR ratio/count remaining (e.g. "39%", "42 / 100", "42 credits")
        pct_match = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", stripped_md)
        ratio_match = None if pct_match else re.search(r"\b(\d+(?:,\d{3})*)\s*/\s*(\d+(?:,\d{3})*)\b", stripped_md)
        count_match = None if (pct_match or ratio_match) else re.search(
            r"\b(\d+(?:,\d{3})*(?:\.\d+)?)\s*(credits?|requests?|msgs?|messages?|prompts?|left|remaining)\b",
            stripped_md,
            re.IGNORECASE,
        )

        if not (pct_match or ratio_match or count_match):
            # Could be a model-group section heading above indented 5h / weekly rows
            if _is_heading_line(stripped_md):
                current_group = stripped_md.strip("# :-•·")
            continue

        # Handle pipe-delimited Markdown tables cleanly when present
        remaining_fraction: float | None = None
        remaining_amount: Any = None
        label_source = ""
        reset_source = ""

        if "|" in stripped_md and stripped_md.count("|") >= 2:
            cells = [c.strip() for c in stripped_md.strip("|").split("|")]
            val_idx = -1
            for ci, cell in enumerate(cells):
                if re.search(r"\d+(?:\.\d+)?\s*%|\d+\s*/\s*\d+|\b\d+\s*(?:credits?|left|remaining)\b", cell, re.IGNORECASE):
                    val_idx = ci
                    break
            if val_idx != -1:
                label_source = " ".join(c for c in cells[:val_idx] if c)
                reset_source = " ".join(c for c in cells[val_idx + 1 :] if c)
                val_cell = cells[val_idx]
                pm = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", val_cell)
                rm = re.search(r"(\d+(?:,\d{3})*)\s*/\s*(\d+(?:,\d{3})*)", val_cell)
                if pm:
                    remaining_fraction = max(0.0, min(1.0, float(pm.group(1)) / 100.0))
                elif rm:
                    num = int(rm.group(1).replace(",", ""))
                    den = max(1, int(rm.group(2).replace(",", "")))
                    remaining_fraction = max(0.0, min(1.0, num / den))
                    remaining_amount = f"{num}/{den}"
                else:
                    remaining_amount = val_cell
            else:
                continue
        else:
            match = pct_match or ratio_match or count_match
            assert match is not None
            label_source = stripped_md[: match.start()].strip(" |:\t·-•")
            reset_source = stripped_md[match.end() :].strip(" |:\t·-•")
            if pct_match:
                remaining_fraction = max(0.0, min(1.0, float(pct_match.group(1)) / 100.0))
            elif ratio_match:
                num = int(ratio_match.group(1).replace(",", ""))
                den = max(1, int(ratio_match.group(2).replace(",", "")))
                remaining_fraction = max(0.0, min(1.0, num / den))
                remaining_amount = f"{num}/{den}"
            elif count_match:
                remaining_amount = f"{count_match.group(1)} {count_match.group(2).lower()}"

        # Also check if a window hint appeared after the percentage (e.g. "39% (weekly) resets in 4d")
        label_clean, window_hint = _clean_group_and_window(label_source, fallback_group=current_group)
        if not window_hint:
            _, window_hint = _clean_group_and_window(reset_source)

        reset_time, reset_sec = parse_human_reset_time(reset_source, ref)
        win_suffix = window_hint or ("five_hour" if (reset_sec is not None and reset_sec <= 6 * 3600) else "weekly")
        bid_base = re.sub(r"[^a-z0-9]+", "_", label_clean.lower()).strip("_") or f"quota_{idx}"
        bid = f"{bid_base}_{re.sub(r'[^a-z0-9]+', '_', win_suffix.lower()).strip('_')}"

        # Ensure unique IDs if multiple identical labels exist
        existing_ids = {b["id"] for b in buckets}
        if bid in existing_ids:
            bid = f"{bid}_{idx}"

        buckets.append(
            normalize_bucket_entry(
                bid,
                {
                    "label": label_clean,
                    "window": window_hint or "",
                    "remaining_fraction": remaining_fraction,
                    "remaining_amount": remaining_amount,
                    "reset_time": reset_time,
                    "reset_in_seconds": reset_sec,
                },
                ref,
            )
        )

    return {
        "buckets": buckets,
        "plan_name": plan_name,
        "email": email,
        "credit_balance": credit_balance,
    }


def parse_usage_text_fallback(text: str, ref: dt.datetime) -> list[dict[str, Any]]:
    """Backwards-compatible wrapper returning parsed quota buckets from text."""
    return parse_usage_text_rich(text, ref)["buckets"]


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

    unwrapped_json, unwrapped_text, envelope_err = unwrap_cli_envelope(raw_json)
    if envelope_err and not error_message:
        error_message = envelope_err

    raw_dict = unwrapped_json if isinstance(unwrapped_json, dict) else {}
    buckets = extract_buckets_from_json(unwrapped_json, ref_dt)

    text_meta: dict[str, Any] = {}
    parse_target_text = unwrapped_text if unwrapped_text is not None else raw_text
    if not buckets and parse_target_text:
        text_meta = parse_usage_text_rich(parse_target_text, ref_dt)
        buckets = text_meta["buckets"]

    # Extract plan, account, credits, and estimated cost if provided
    account_obj = raw_dict.get("account") if isinstance(raw_dict.get("account"), dict) else {}
    plan_obj = raw_dict.get("plan") if isinstance(raw_dict.get("plan"), dict) else {}
    credits_obj = raw_dict.get("credits") if isinstance(raw_dict.get("credits"), dict) else {}
    cost_obj = raw_dict.get("cost") if isinstance(raw_dict.get("cost"), dict) else {}

    tier = (
        raw_dict.get("subscription_tier")
        or raw_dict.get("subscriptionTier")
        or raw_dict.get("plan_tier")
        or plan_obj.get("name")
        or plan_obj.get("tier")
        or account_obj.get("subscription_tier")
        or text_meta.get("plan_name")
        or prev.get("plan", {}).get("name")
    )
    email = (
        raw_dict.get("email")
        or account_obj.get("email")
        or text_meta.get("email")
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
        credit_balance = text_meta.get("credit_balance")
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


def fetch_agy_credits(agy_bin: str, timeout_sec: int = 8) -> int | float | None:
    """Best-effort query for Google One AI Credits balance via `agy -p "/credits" --output-format json`."""
    try:
        proc = subprocess.run(
            [agy_bin, "-p", "/credits", "--output-format", "json"],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None

    stdout = (proc.stdout or "").strip()
    if proc.returncode != 0 or not stdout:
        return None

    text = stdout
    try:
        parsed = json.loads(stdout)
        _, unwrapped, err = unwrap_cli_envelope(parsed)
        if err:
            return None
        if isinstance(parsed, dict):
            for key in ("balance", "remaining", "ai_credits", "credits"):
                v = parsed.get(key)
                if isinstance(v, (int, float)):
                    return v
        if unwrapped:
            text = unwrapped
    except json.JSONDecodeError:
        pass

    clean = re.sub(r"\x1b\[[0-9;]*m", "", text)
    for line in clean.splitlines():
        low = line.lower()
        if any(k in low for k in ("balance", "remaining", "available", "ai credits", "credits")):
            m = re.search(r"(\d+(?:,\d{3})*(?:\.\d+)?)", line)
            if m:
                val_str = m.group(1).replace(",", "")
                return float(val_str) if "." in val_str else int(val_str)
    return None


def parse_conversations_list_output(text: str) -> list[dict[str, str]]:
    """Parse `agy conversations list` rows into [{id, status, title}]."""
    rows: list[dict[str, str]] = []
    for raw_line in text.splitlines():
        clean = re.sub(r"\x1b\[[0-9;]*m", "", raw_line).strip()
        if not clean:
            continue
        low = clean.lower()
        if low.startswith("id ") or low.startswith("id\t") or re.fullmatch(r"[\s\-=─]+", clean):
            continue
        # Match UUID or conversation ID followed by columns containing `active` or `idle`
        m = re.match(
            r"^([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[a-zA-Z0-9_-]{8,64})\s+(.+)$",
            clean,
        )
        if not m:
            continue
        conv_id = m.group(1)
        rest = m.group(2)
        status_m = re.search(r"\b(active|running|idle)\b", rest, re.IGNORECASE)
        if not status_m:
            continue
        status = status_m.group(1).lower()
        title = rest[status_m.end() :].strip(" |-\t")
        rows.append({
            "id": conv_id,
            "status": "running" if status in ("active", "running") else "idle",
            "title": title or f"Session ({conv_id[:8]})",
        })
    return rows


def scan_active_conversations(
    agy_bin: str | None,
    jobs_dir: Path,
    ref: dt.datetime | None = None,
    timeout_sec: int = 8,
) -> list[dict[str, Any]]:
    """Query strictly read-only `agy conversations list` to discover active App/CLI sessions."""
    if not agy_bin:
        return []
    try:
        proc = subprocess.run(
            [agy_bin, "conversations", "list"],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []

    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return []

    ref_dt = ref or now_utc()
    now_iso = iso_utc(ref_dt)
    rows = parse_conversations_list_output(proc.stdout)
    active_ids: set[str] = set()
    discovered: list[dict[str, Any]] = []

    for row in rows:
        conv_id = row["id"]
        safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", conv_id).strip("._")[:96] or "conv"
        job_path = jobs_dir / f"{safe_name}.json"
        existing = read_json_file(job_path)

        if row["status"] == "running":
            active_ids.add(conv_id)
            if existing.get("source") in ("hook", "statusline") and existing.get("status") in ("running", "waiting"):
                # Enrich title if the hook had a generic title, but preserve richer live step
                if (not existing.get("title") or existing["title"] == "Antigravity Job") and row["title"]:
                    existing["title"] = row["title"]
                    existing["updated_at"] = now_iso
                    atomic_write_json(job_path, existing)
                discovered.append(existing)
                continue

            record = {
                "schema_version": 1,
                "id": conv_id,
                "environment": existing.get("environment") or "app",
                "environment_label": existing.get("environment_label") or "App / CLI",
                "title": row["title"] if row["title"] != "(untitled)" else (existing.get("title") or f"Session ({conv_id[:8]})"),
                "workspace": existing.get("workspace") or "",
                "model": existing.get("model") or "",
                "status": "running",
                "phase": existing.get("phase") or "Active",
                "current_step": existing.get("current_step") or "Active session",
                "steps": existing.get("steps") or [],
                "step_progress": existing.get("step_progress"),
                "active_subagents": existing.get("active_subagents") or 0,
                "started_at": existing.get("started_at") or now_iso,
                "updated_at": now_iso,
                "source": "conversations_list",
            }
            atomic_write_json(job_path, record)
            discovered.append(record)
        elif existing.get("source") == "conversations_list" and existing.get("status") == "running":
            existing["status"] = "completed"
            existing["phase"] = "Completed"
            existing["current_step"] = "Finished"
            existing["updated_at"] = now_iso
            atomic_write_json(job_path, existing)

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
    parser.add_argument("--scan-jobs-only", action="store_true", help="Only scan local conversations and transcripts for active jobs.")
    parser.add_argument("--print-path", action="store_true", help="Print state.json path and exit.")
    parser.add_argument("--debug", action="store_true", help="Print raw unwrapped `agy usage` response and parsed JSON.")
    parser.add_argument("--quiet", action="store_true", help="Suppress stdout summary.")
    args = parser.parse_args(argv)

    state_path = args.state_file or get_state_path()
    jobs_dir = state_path.parent / "jobs"
    if args.print_path:
        print(state_path)
        return 0

    agy_bin = find_agy_binary()

    if args.scan_jobs_only:
        found_t = scan_local_transcripts(jobs_dir)
        found_c = scan_active_conversations(agy_bin, jobs_dir)
        if not args.quiet:
            print(f"Scanned local jobs -> {len(found_c)} active conversation(s), {len(found_t)} recent transcript(s)")
        return 0

    if args.set_overage is not None:
        set_overage_setting(args.set_overage == "on")

    cli_settings = read_cli_settings()
    prev_state = read_json_file(state_path)

    # Passively discover any local jobs across ~/.gemini/* environments and `agy conversations list`
    try:
        scan_local_transcripts(jobs_dir)
        scan_active_conversations(agy_bin, jobs_dir)
    except Exception:
        pass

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

    # Fetch Google One AI Credits balance if not already included in `agy usage`
    if (
        state["status"] == "ok"
        and not state["plan"]["is_workspace"]
        and not state["account"]["byok_active"]
        and state["credits"]["balance"] is None
    ):
        bal = fetch_agy_credits(agy_bin)
        if bal is not None:
            state["credits"]["balance"] = bal

    atomic_write_json(state_path, state)

    if args.debug:
        _, unwrapped, _ = unwrap_cli_envelope(raw_json)
        print("=== UNWRAPPED AGY USAGE ===")
        print(unwrapped if unwrapped is not None else (raw_text or "<empty>"))
        print("=== PARSED STATE.JSON ===")
        print(json.dumps(state, indent=2))
    elif not args.quiet:
        print(f"Synced {len(state['buckets'])} quota bucket(s) -> {state_path} (status={state['status']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
