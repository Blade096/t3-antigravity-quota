#!/usr/bin/env python3
"""Local HTTP usage-limit source for T3 Code backed by `agy --print /usage`.

Implements T3 Code's `version: 1` HTTP quota source contract:
  GET http://127.0.0.1:18766/usage

Design highlights:
- Uses only the official `agy --print /usage --output-format json` CLI command
  (no OAuth token extraction, no keyring access, no private Google endpoints).
- Zero idle polling: only refreshes on demand when requested and the cache is
  older than `--ttl` (default 300s / 5 min).
- Stale-while-revalidate: responds immediately from memory/disk cache (<2ms)
  and refreshes asynchronously in the background so T3 never hits HTTP timeouts.
- Zero third-party dependencies (Python 3 standard library only).
"""

from __future__ import annotations

import argparse
import hmac
import json
import math
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_NAME = "agy-usage-http"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("AGY_USAGE_HTTP_PORT", "18766"))
DEFAULT_TTL_SECS = int(os.environ.get("AGY_USAGE_TTL_SECS", "300"))
DEFAULT_MAX_STALE_SECS = int(os.environ.get("AGY_USAGE_MAX_STALE_SECS", "1800"))
DEFAULT_COLD_WAIT_SECS = 8.0
DEFAULT_INSTANCE_ID = os.environ.get("AGY_PROVIDER_INSTANCE_ID", "antigravity")
DEFAULT_LANG = os.environ.get("AGY_USAGE_LANG", "en").lower()
VALID_STYLES = ("plain", "bars", "dots", "lines", "theme", "native")
_env_style = os.environ.get("AGY_USAGE_STYLE", "plain").lower()
DEFAULT_STYLE = _env_style if _env_style in VALID_STYLES else "plain"
AUTH_TOKEN = os.environ.get("AGY_USAGE_TOKEN", "").strip()

CACHE_DIR = Path.home() / ".cache"

UNSET_ENV_KEYS = (
    "AGY_USAGE_TOKEN",
    "GEMINI_HOME",
    "ANTIGRAVITY_APP_DATA_DIR",
    "ANTIGRAVITY_LS_ADDRESS",
    "ANTIGRAVITY_AGENT",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_TRAJECTORY_ID",
    "ANTIGRAVITY_SOURCE_METADATA",
    "AGY_ACP_FORCE_FILE_STORAGE",
    "BROWSER",
)

TZ_OFFSETS = {
    "UTC": 0,
    "GMT": 0,
    "EST": -5,
    "EDT": -4,
    "CST": -6,
    "CDT": -5,
    "MST": -7,
    "MDT": -6,
    "PST": -8,
    "PDT": -7,
    "JST": 9,
    "HKT": 8,
    "SGT": 8,
}

QUOTA_LINE_RE = re.compile(
    r"^(?P<group>.+?)\s{2,}(?P<window>.+?Limit\s+Remaining)\s+(?P<pct>\d+(?:\.\d+)?)%\s+(?P<reset>.+?)\s*$",
    re.IGNORECASE,
)

WINDOW_LABELS = {
    "en": {
        "5h": ("five_hour", "session", "5-hour", 300, 1),
        "five hour limit remaining": ("five_hour", "session", "5-hour", 300, 1),
        "weekly": ("weekly", "weekly", "Weekly", 10080, 2),
        "weekly limit remaining": ("weekly", "weekly", "Weekly", 10080, 2),
        "daily": ("daily", "session", "Daily", 1440, 1),
        "daily limit remaining": ("daily", "session", "Daily", 1440, 1),
        "monthly": ("monthly", "monthly", "Monthly", 43200, 3),
        "monthly limit remaining": ("monthly", "monthly", "Monthly", 43200, 3),
    },
    "zh": {
        "5h": ("five_hour", "session", "5小时", 300, 1),
        "five hour limit remaining": ("five_hour", "session", "5小时", 300, 1),
        "weekly": ("weekly", "weekly", "每周", 10080, 2),
        "weekly limit remaining": ("weekly", "weekly", "每周", 10080, 2),
        "daily": ("daily", "session", "每日", 1440, 1),
        "daily limit remaining": ("daily", "session", "每日", 1440, 1),
        "monthly": ("monthly", "monthly", "每月", 43200, 3),
        "monthly limit remaining": ("monthly", "monthly", "每月", 43200, 3),
    },
}

GROUP_SPEC = {
    "gemini models": ("gemini", "Gemini", 1),
    "gemini 4 argon": ("gemini_4_argon", "Gemini 4 Argon", 2),
    "gemini 4 argon models": ("gemini_4_argon", "Gemini 4 Argon", 2),
    "claude and gpt models": ("claude_gpt", "Claude & GPT", 3),
    "claude & gpt models": ("claude_gpt", "Claude & GPT", 3),
}


def normalize_group(raw_group: str) -> tuple[str, str, int]:
    key = raw_group.lower().strip()
    if key in GROUP_SPEC:
        return GROUP_SPEC[key]
    cleaned = re.sub(r"\s+models$", "", raw_group.strip(), flags=re.IGNORECASE)
    order = 2 if key.startswith("gemini") else 99
    return slugify(cleaned), cleaned, order


def _bar_filled_count(remaining_pct: float, segments: int = 10) -> int:
    pct = max(0.0, min(100.0, remaining_pct))
    filled = int(round(pct / 100.0 * segments))
    if pct < 100.0 and filled == segments:
        filled = segments - 1
    elif pct > 0.0 and filled == 0:
        filled = 1
    return filled


def make_unicode_bar(remaining_pct: float, segments: int = 10) -> str:
    pct = max(0.0, min(100.0, remaining_pct))
    fill_ch = "🟩" if pct >= 50 else ("🟨" if pct >= 20 else "🟥")
    filled = _bar_filled_count(pct, segments)
    return (fill_ch * filled) + ("⬜" * (segments - filled))


def make_stock_bar(remaining_pct: float, style: str, segments: int = 10) -> str:
    filled = _bar_filled_count(remaining_pct, segments)
    if style == "lines":
        return ("━" * filled) + ("─" * (segments - filled))
    if style == "dots":
        return ("●" * filled) + ("○" * (segments - filled))
    # Use matching geometric squares (■/□, U+25A0/U+25A1) instead of █/░ (U+2588/U+2591),
    # which have mismatched fallback glyph heights and uneven subpixel seams on iOS.
    return ("■" * filled) + ("□" * (segments - filled))


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    print(f"[{ts}] {msg}", flush=True)


def parse_reset_iso(raw_reset: str | None) -> str | None:
    if not isinstance(raw_reset, str) or not raw_reset.strip():
        return None
    raw = raw_reset.strip()
    dt = None

    if "T" in raw:
        try:
            iso_candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            dt = datetime.fromisoformat(iso_candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except ValueError:
            dt = None

    if dt is None:
        m = re.match(
            r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})(?::(\d{2}))?\s+([A-Za-z]{2,5}|[+-]\d{2}:?\d{2})$",
            raw,
        )
        if not m:
            return None
        dt_part, sec_part, tz_part = m.group(1), m.group(2) or "00", m.group(3)
        try:
            naive = datetime.strptime(f"{dt_part}:{sec_part}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
        tz_upper = tz_part.upper()
        if tz_upper in TZ_OFFSETS:
            tzinfo = timezone(timedelta(hours=TZ_OFFSETS[tz_upper]))
        elif re.match(r"^[+-]\d{2}:?\d{2}$", tz_part):
            sign = 1 if tz_part[0] == "+" else -1
            digits = tz_part[1:].replace(":", "")
            tz_h, tz_m = int(digits[:2]), int(digits[2:])
            if tz_h > 23 or tz_m > 59:
                return None
            tzinfo = timezone(timedelta(hours=sign * tz_h, minutes=sign * tz_m))
        else:
            tzinfo = timezone.utc
        dt = naive.replace(tzinfo=tzinfo)

    if dt.year <= 1970:
        return None
    try:
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        return None


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "other"


def endpoint_files(host: str, port: int) -> tuple[Path, Path, Path]:
    if host == DEFAULT_HOST and port == 18766:
        stem = APP_NAME
    else:
        stem = f"{APP_NAME}-{slugify(host)}-{port}"
    return (
        CACHE_DIR / f"{stem}.json",
        CACHE_DIR / f"{stem}.pid",
        CACHE_DIR / f"{stem}.log",
    )


def _write_private_atomic(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        tmp.replace(target)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def parse_finite_float(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if math.isfinite(num) else None


def _compute_pace_step(resets_at: str | None, window_mins: int | None) -> int | None:
    if not resets_at or not window_mins or window_mins <= 0:
        return None
    try:
        reset_dt = datetime.fromisoformat(resets_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    secs_left = (reset_dt - datetime.now(timezone.utc)).total_seconds()
    window_secs = window_mins * 60.0
    if secs_left <= 0 or secs_left > window_secs * 1.05:
        return None
    frac = min(1.0, secs_left / window_secs)
    return max(1, min(19, int(round(frac * 20))))


def apply_pace_marker(bar: str, resets_at: str | None, window_mins: int | None) -> str:
    """Encode remaining-time pace (1..19 / 20) directly into the 10 emoji squares.

    Every character stays an Emoji_Presentation=Yes square (🟩🟨🟥⬜⬛🟦🟪🟫) so
    Blink/HarfBuzz keeps all 10 characters in a single shaping run on macOS,
    Windows, and Linux, ligaturing into one atomic COLRv0 bar + pace tick.
    """
    pace_step = _compute_pace_step(resets_at, window_mins)
    if pace_step is None:
        return bar
    slot = (pace_step - 1) // 2
    is_even = pace_step % 2 == 0
    chars = list(bar)
    if slot >= len(chars):
        return bar
    is_filled = chars[slot] != "\u2b1c"
    if is_filled:
        chars[slot] = "\U0001f7e6" if is_even else "\u2b1b"  # 🟦 or ⬛
    else:
        chars[slot] = "\U0001f7eb" if is_even else "\U0001f7ea"  # 🟫 or 🟪
    return "".join(chars)


def apply_invisible_pace(bar: str, resets_at: str | None, window_mins: int | None) -> str:
    """Encode remaining-time pace (1..19 / 20) invisibly inside the 10 bar chars.

    Inserts one zero-width format character (U+2063 odd / U+2064 even) after the
    pace slot so stock T3 / iOS renders clean bars while the custom theme's
    COLRv0 GSUB font renders the exact 6px cutout + 2px pace tick.
    (Avoids U+200C ZWNJ, which intentionally breaks OpenType ligatures in HarfBuzz.)
    """
    pace_step = _compute_pace_step(resets_at, window_mins)
    if pace_step is None:
        return bar
    slot = (pace_step - 1) // 2
    marker = "\u2064" if (pace_step % 2 == 0) else "\u2063"
    chars = list(bar)
    if slot >= len(chars):
        return bar
    chars.insert(slot + 1, marker)
    return "".join(chars)


def encode_invisible_state(
    remaining_pct: float, resets_at: str | None, window_mins: int | None
) -> str:
    """Encode (filled 0..10, pace 0..19) as one zero-width Variation Selector (U+E0100..U+E01DB).

    - iOS / stock T3 renders U+E0100..U+E01DB at exact 0.00px with zero tofu box,
      zero layout shift, zero VoiceOver noise, and survives `.trim()`.
    - Desktop custom theme maps U+E0100..U+E01DB via 1-step GSUB SingleSubst
      directly into the fluid Variable COLRv0 purple bar + 135° hatch + pace tick.
    """
    filled = _bar_filled_count(remaining_pct, 10)
    pace = _compute_pace_step(resets_at, window_mins) or 0
    return chr(0xE0100 + filled * 20 + pace)


def build_raw_entry(
    raw_group: str,
    raw_window: str,
    remaining_pct: float,
    raw_reset: str | None,
) -> dict:
    g_slug, g_label, g_order = normalize_group(raw_group)
    w_key = raw_window.lower().strip()
    en_meta = WINDOW_LABELS["en"].get(
        w_key, (slugify(raw_window), "other", raw_window, None, 99)
    )
    zh_meta = WINDOW_LABELS["zh"].get(w_key, en_meta)
    w_slug, w_kind, w_label_en, w_mins, w_order = en_meta
    w_label_zh = zh_meta[2]
    clamped_rem = max(0.0, min(100.0, remaining_pct))
    return {
        "gSlug": g_slug,
        "gLabel": g_label,
        "gOrder": g_order,
        "wSlug": w_slug,
        "wKind": w_kind,
        "wLabelEn": w_label_en,
        "wLabelZh": w_label_zh,
        "wMins": w_mins,
        "wOrder": w_order,
        "remainingPct": round(clamped_rem, 4),
        "resetsAt": parse_reset_iso(raw_reset),
    }


def pace_arrow(used_pct: float, resets_at: str | None, window_mins: int | None) -> str:
    """T3's own pace rule (5 points either side) as one arrow; the native theme draws its icon."""
    if not resets_at or not window_mins or window_mins <= 0:
        return ""
    try:
        reset_dt = datetime.fromisoformat(resets_at.replace("Z", "+00:00"))
    except ValueError:
        return ""
    secs_left = (reset_dt - datetime.now(timezone.utc)).total_seconds()
    elapsed_pct = 100.0 * max(0.0, min(1.0, 1.0 - secs_left / (window_mins * 60.0)))
    diff = used_pct - elapsed_pct
    return "\u2197" if diff > 5 else ("\u2198" if diff < -5 else "\u2192")


def format_entries_to_accounts(
    entries: list[dict], instance_id: str, lang: str, style: str
) -> list[dict]:
    if not entries:
        return []
    ordered = sorted(
        entries,
        key=lambda e: (e["gOrder"], e["gSlug"], e["wOrder"], f"{e['gSlug']}_{e['wSlug']}"),
    )

    if style in ("theme", "native"):
        windows: list[dict] = []
        one_group = len({e["gSlug"] for e in ordered}) == 1
        for e in ordered:
            rem = max(0.0, min(100.0, float(e["remainingPct"])))
            used_pct = int(round(100.0 - rem))
            rem_display = int(round(rem))
            w_label = e["wLabelZh"] if lang == "zh" else e["wLabelEn"]
            title = f"{e['gLabel']} · {w_label}"
            pace = ""
            if style == "native":
                title = w_label if one_group else title
                pace = pace_arrow(used_pct, e.get("resetsAt"), e.get("wMins"))
            bar = apply_pace_marker(make_unicode_bar(rem), e.get("resetsAt"), e.get("wMins"))
            win: dict = {
                "id": f"{e['gSlug']}_{e['wSlug']}",
                "kind": e["wKind"],
                "label": f"{bar}{title}\n{rem_display}%{pace}",
                "usedPercent": used_pct,
            }
            if e.get("resetsAt"):
                win["resetsAt"] = e["resetsAt"]
            if e.get("wMins") is not None:
                win["windowDurationMins"] = e["wMins"]
            windows.append(win)
        acct: dict = {
            "id": "antigravity",
            "label": "Antigravity",
            "windows": windows,
        }
        if instance_id:
            acct["providerInstanceId"] = instance_id
        return [acct]

    # Stock-friendly grouped accounts (`bars`, `lines`, `plain`):
    # Group by model (`Gemini`, `Claude & GPT`, ...), no duplicate subtitle or %,
    # fixed-width monochrome Unicode bar before window name for crisp alignment.
    grouped: dict[str, dict] = {}
    for e in ordered:
        g_slug = e["gSlug"]
        if g_slug not in grouped:
            acct = {
                "id": f"antigravity_{g_slug}",
                "label": e["gLabel"],
                "windows": [],
            }
            if instance_id:
                acct["providerInstanceId"] = instance_id
            grouped[g_slug] = acct
        rem = max(0.0, min(100.0, float(e["remainingPct"])))
        used_pct = int(round(100.0 - rem))
        w_label = e["wLabelZh"] if lang == "zh" else e["wLabelEn"]
        if style == "plain":
            label = f"{encode_invisible_state(rem, e.get('resetsAt'), e.get('wMins'))}{w_label}"
        else:
            bar = apply_invisible_pace(make_stock_bar(rem, style), e.get("resetsAt"), e.get("wMins"))
            label = f"{bar}\u2002{w_label}"
        win = {
            "id": f"{g_slug}_{e['wSlug']}",
            "kind": e["wKind"],
            "label": label,
            "usedPercent": used_pct,
        }
        if e.get("resetsAt"):
            win["resetsAt"] = e["resetsAt"]
        if e.get("wMins") is not None:
            win["windowDurationMins"] = e["wMins"]
        grouped[g_slug]["windows"].append(win)
    return list(grouped.values())


def parse_json_usage_to_entries(stdout: str) -> list[dict] | None:
    try:
        doc = json.loads(stdout)
    except json.JSONDecodeError:
        return None

    if not isinstance(doc, dict):
        return None
    cmd_obj = doc.get("command")
    if not isinstance(cmd_obj, dict):
        return None
    data_obj = cmd_obj.get("data")
    if not isinstance(data_obj, dict):
        return None
    groups_raw = data_obj.get("groups")
    if not isinstance(groups_raw, list) or not groups_raw:
        return None

    entries: list[dict] = []
    for grp in groups_raw:
        if not isinstance(grp, dict):
            continue
        raw_group = str(grp.get("name") or "").strip()
        buckets = grp.get("buckets")
        if not raw_group or not isinstance(buckets, list) or not buckets:
            continue
        for b in buckets:
            if not isinstance(b, dict):
                continue
            frac = parse_finite_float(b.get("remaining_fraction"))
            if frac is None:
                continue
            raw_win = str(b.get("window") or b.get("name") or "other")
            entries.append(build_raw_entry(raw_group, raw_win, frac * 100.0, b.get("reset_time")))

    return entries or None


def parse_text_usage_to_entries(stdout: str) -> list[dict]:
    if not isinstance(stdout, str):
        return []
    entries: list[dict] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line or line.lower().startswith("quota"):
            continue

        raw_group = raw_window = raw_reset = None
        remaining_pct = None

        if "\t" in line:
            parts = [p.strip() for p in line.split("\t") if p.strip()]
            if len(parts) >= 4 and parts[2].endswith("%"):
                parsed_pct = parse_finite_float(parts[2].rstrip("%"))
                if parsed_pct is not None:
                    remaining_pct = parsed_pct
                    raw_group, raw_window, raw_reset = parts[0], parts[1], parts[3]

        if remaining_pct is None:
            m = QUOTA_LINE_RE.match(line)
            if not m:
                continue
            parsed_pct = parse_finite_float(m.group("pct"))
            if parsed_pct is None:
                continue
            raw_group = m.group("group").strip()
            raw_window = m.group("window").strip()
            remaining_pct = parsed_pct
            raw_reset = m.group("reset").strip()

        entries.append(build_raw_entry(raw_group, raw_window, remaining_pct, raw_reset))

    return entries


ERROR_MESSAGES = {
    "warming_up": "Quota cache warming up; retry shortly.",
    "cli_not_found": "agy CLI executable not found on server.",
    "cli_timeout": "agy CLI timed out while querying usage.",
    "cli_failed": "agy CLI exited with an error; check bridge log.",
    "parse_failed": "Unable to parse agy /usage output; check bridge log.",
    "refresh_error": "Quota refresh failed; check bridge log.",
    "stale_expired": "Cached quota snapshot expired and refresh is failing; check bridge log.",
}


class UsageCache:
    def __init__(
        self,
        ttl_secs: int,
        instance_id: str,
        lang: str,
        style: str,
        agy_bin: str,
        cache_file: Path,
        max_stale_secs: int = DEFAULT_MAX_STALE_SECS,
    ) -> None:
        self.ttl_secs = max(30, ttl_secs)
        self.max_stale_secs = max(self.ttl_secs, max_stale_secs)
        self.instance_id = instance_id
        self.lang = lang
        self.style = style
        self.agy_bin = agy_bin
        self.cache_file = cache_file
        self._lock = threading.Lock()
        self._refreshing = False
        self._closing = False
        self._active_proc: subprocess.Popen[str] | None = None
        self._refresh_done = threading.Event()
        self._refresh_done.set()
        self._entries: list[dict] | None = None
        self._fetched_at: float = 0.0
        self._backoff_secs: int = 0
        self._next_retry_at: float = 0.0
        self._last_error_code: str | None = None
        self._load_disk_cache()

    def _config_key(self) -> dict:
        return {
            "layout": "entries-v3",
            "agyBin": self.agy_bin,
        }

    def _build_payload(self, entries: list[dict], lang: str | None = None, style: str | None = None) -> dict:
        use_lang = lang if lang in ("en", "zh") else self.lang
        use_style = style if style in VALID_STYLES else self.style
        return {
            "version": 1,
            "accounts": format_entries_to_accounts(entries, self.instance_id, use_lang, use_style),
        }

    def _load_disk_cache(self) -> None:
        try:
            if not self.cache_file.exists():
                return
            data = json.loads(self.cache_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            if data.get("config") != self._config_key():
                log(f"Ignoring disk cache {self.cache_file} (config changed)")
                return
            entries = data.get("entries")
            fetched_at = parse_finite_float(data.get("fetchedAt"))
            age = (time.time() - fetched_at) if fetched_at is not None else None
            if (
                age is not None
                and 0.0 <= age < self.max_stale_secs
                and isinstance(entries, list)
                and entries
                and all(isinstance(e, dict) and "gSlug" in e and "remainingPct" in e for e in entries)
            ):
                self._entries = entries
                self._fetched_at = fetched_at
                log(f"Loaded warm cache from {self.cache_file}")
        except Exception as exc:
            log(f"Ignore unreadable cache file: {exc}")

    def _save_disk_cache(self, entries: list[dict], fetched_at: float) -> None:
        try:
            _write_private_atomic(
                self.cache_file,
                json.dumps(
                    {
                        "fetchedAt": fetched_at,
                        "config": self._config_key(),
                        "entries": entries,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        except Exception as exc:
            log(f"Failed writing cache file: {exc}")

    def _record_failure_locked(self, code: str) -> int:
        next_backoff = 30 if self._backoff_secs <= 0 else self._backoff_secs * 2
        self._backoff_secs = min(self.ttl_secs, next_backoff)
        self._next_retry_at = time.time() + self._backoff_secs
        self._last_error_code = code
        return self._backoff_secs

    @staticmethod
    def _terminate_proc_tree(proc: subprocess.Popen[str], force: bool = False) -> None:
        if os.name != "nt":
            sig = signal.SIGKILL if force else signal.SIGTERM
            try:
                os.killpg(proc.pid, sig)
                return
            except ProcessLookupError:
                return
            except Exception:
                pass
        if proc.poll() is not None:
            return
        try:
            if force:
                proc.kill()
            else:
                proc.terminate()
        except Exception:
            pass

    def _run_refresh(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k not in UNSET_ENV_KEYS}
        t0 = time.time()
        proc: subprocess.Popen[str] | None = None
        try:
            with self._lock:
                if self._closing:
                    return
                popen_kwargs: dict = {
                    "env": clean_env,
                    "stdin": subprocess.DEVNULL,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.PIPE,
                    "text": True,
                }
                if os.name != "nt":
                    popen_kwargs["start_new_session"] = True
                proc = subprocess.Popen(
                    [self.agy_bin, "--print", "/usage", "--output-format", "json", "--log-file", os.devnull],
                    **popen_kwargs,
                )
                self._active_proc = proc

            try:
                stdout, _stderr = proc.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                self._terminate_proc_tree(proc, force=True)
                try:
                    proc.communicate(timeout=2.0)
                except Exception:
                    pass
                with self._lock:
                    backoff = self._record_failure_locked("cli_timeout")
                log(
                    f"agy refresh timed out after 60s (code=cli_timeout, retry backoff {backoff}s); "
                    "run `agy --print /usage --output-format json` locally to inspect"
                )
                return

            with self._lock:
                if self._closing:
                    return

            entries = None
            if proc.returncode == 0 and stdout:
                entries = parse_json_usage_to_entries(stdout)
                if not entries:
                    # Fallback if CLI returned text or response string inside JSON object
                    resp_text = stdout
                    try:
                        parsed_doc = json.loads(stdout)
                        if isinstance(parsed_doc, dict) and isinstance(parsed_doc.get("response"), str):
                            resp_text = parsed_doc["response"]
                    except Exception:
                        pass
                    entries = parse_text_usage_to_entries(resp_text)

            if proc.returncode == 0 and entries:
                now = time.time()
                with self._lock:
                    self._entries = entries
                    self._fetched_at = now
                    self._backoff_secs = 0
                    self._next_retry_at = 0.0
                    self._last_error_code = None
                self._save_disk_cache(entries, now)
                groups_count = len({e["gSlug"] for e in entries})
                log(f"Refreshed agy quota ({groups_count} groups, {len(entries)} windows) in {now - t0:.1f}s")
            else:
                code = "cli_failed" if proc.returncode != 0 else "parse_failed"
                with self._lock:
                    backoff = self._record_failure_locked(code)
                log(
                    f"agy refresh failed (code={code}, rc={proc.returncode}, retry backoff {backoff}s); "
                    "run `agy --print /usage --output-format json` locally to inspect"
                )
        except FileNotFoundError:
            with self._lock:
                backoff = self._record_failure_locked("cli_not_found")
            log(
                f"agy binary not found (code=cli_not_found, retry backoff {backoff}s); "
                "check PATH or pass --agy-bin"
            )
        except Exception as exc:
            with self._lock:
                backoff = self._record_failure_locked("refresh_error")
            log(
                f"agy refresh exception (code=refresh_error, type={type(exc).__name__}, retry backoff {backoff}s); "
                "run `agy --print /usage --output-format json` locally to inspect"
            )
        finally:
            with self._lock:
                if self._active_proc is proc:
                    self._active_proc = None
                self._refreshing = False
                self._refresh_done.set()

    def _spawn_refresh_locked(self) -> threading.Event | None:
        if self._closing:
            return None
        if not self._refreshing:
            self._refreshing = True
            self._refresh_done.clear()
            try:
                threading.Thread(target=self._run_refresh, daemon=True).start()
            except Exception as exc:
                self._refreshing = False
                self._refresh_done.set()
                self._record_failure_locked("refresh_error")
                log(f"Failed starting refresh thread: {type(exc).__name__}")
                return None
        return self._refresh_done

    def trigger_refresh_async(self) -> threading.Event | None:
        with self._lock:
            return self._spawn_refresh_locked()

    def close(self) -> None:
        with self._lock:
            self._closing = True
            proc = self._active_proc
        if proc is not None:
            self._terminate_proc_tree(proc, force=False)
            try:
                proc.wait(timeout=2.0)
            except Exception:
                self._terminate_proc_tree(proc, force=True)
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
            else:
                # Reap any process-group descendants that survived after leader exited
                self._terminate_proc_tree(proc, force=True)

    def get_health(self) -> dict:
        now = time.time()
        with self._lock:
            has_cache = self._entries is not None
            age = round(now - self._fetched_at, 1) if has_cache else None
            expired = has_cache and (now - self._fetched_at) >= self.max_stale_secs
            return {
                "cached": has_cache and not expired,
                "refreshing": self._refreshing,
                "ageSeconds": age,
                "ttlSeconds": self.ttl_secs,
                "maxStaleSeconds": self.max_stale_secs,
                "style": self.style,
                "lang": self.lang,
                "errorCode": self._last_error_code,
            }

    def get_snapshot(
        self,
        force_refresh: bool = False,
        cold_wait_secs: float = DEFAULT_COLD_WAIT_SECS,
        lang: str | None = None,
        style: str | None = None,
    ) -> tuple[dict | None, dict]:
        now = time.time()
        wait_evt: threading.Event | None = None
        should_wait = False
        with self._lock:
            has_cache = self._entries is not None
            age = (now - self._fetched_at) if has_cache else None
            expired = has_cache and age is not None and age >= self.max_stale_secs
            stale = (not has_cache) or (age is not None and age >= self.ttl_secs)
            can_retry = force_refresh or (now >= self._next_retry_at)
            if (force_refresh or stale) and can_retry:
                wait_evt = self._spawn_refresh_locked()
                should_wait = (not has_cache) or expired or force_refresh
            elif self._refreshing and ((not has_cache) or expired):
                wait_evt = self._refresh_done
                should_wait = True

        if should_wait and wait_evt is not None and cold_wait_secs > 0:
            wait_evt.wait(timeout=cold_wait_secs)

        now2 = time.time()
        with self._lock:
            has_cache = self._entries is not None
            age = (now2 - self._fetched_at) if has_cache else None
            expired = has_cache and age is not None and age >= self.max_stale_secs
            entries = list(self._entries) if (has_cache and not expired and self._entries) else None
            retry_after = 5 if self._refreshing else max(5, int(math.ceil(self._next_retry_at - now2)))
            if entries is None:
                if self._refreshing:
                    error_code = "warming_up"
                elif expired:
                    error_code = "stale_expired"
                else:
                    error_code = self._last_error_code or "warming_up"
            else:
                error_code = None
            meta = {
                "cached": entries is not None,
                "refreshing": self._refreshing,
                "ageSeconds": round(age, 1) if age is not None else None,
                "ttlSeconds": self.ttl_secs,
                "errorCode": error_code,
                "retryAfter": retry_after,
            }
        payload = self._build_payload(entries, lang=lang, style=style) if entries is not None else None
        return payload, meta


def make_handler(cache: UsageCache, server_pid: int):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            return

        def _send_json(self, payload: dict, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _check_auth(self) -> bool:
            if not AUTH_TOKEN:
                return True
            expected = f"Bearer {AUTH_TOKEN}".encode("utf-8")
            provided = self.headers.get("Authorization", "").encode("utf-8", errors="replace")
            return hmac.compare_digest(provided, expected)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/health":
                meta = cache.get_health()
                self._send_json({"ok": True, "app": APP_NAME, "pid": server_pid, **meta})
                return

            if parsed.path in ("/", "/usage", "/v1/usage"):
                if not self._check_auth():
                    self._send_json({"error": "unauthorized"}, status=401)
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                force = qs.get("refresh", ["0"])[0] in ("1", "true", "yes")
                q_style = qs.get("style", [None])[0]
                if q_style is not None:
                    q_style = q_style.lower().strip()
                q_lang = qs.get("lang", [None])[0]
                if q_lang is not None:
                    q_lang = q_lang.lower().strip()
                payload, meta = cache.get_snapshot(
                    force_refresh=force,
                    cold_wait_secs=DEFAULT_COLD_WAIT_SECS,
                    lang=q_lang,
                    style=q_style,
                )
                if payload is None:
                    code = meta.get("errorCode") or "warming_up"
                    self._send_json(
                        {"error": ERROR_MESSAGES.get(code, ERROR_MESSAGES["refresh_error"]), "code": code},
                        status=503,
                        extra_headers={"Retry-After": str(meta.get("retryAfter", 5))},
                    )
                    return
                self._send_json(payload, status=200)
                return

            self._send_json({"error": "not found"}, status=404)

    return Handler


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def check_health(host: str, port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/health", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and data.get("ok") and data.get("app") == APP_NAME:
                return data
    except Exception:
        return None
    return None


def _read_pid_record(pid_file: Path) -> int | None:
    raw = pid_file.read_text(encoding="utf-8").strip()
    if not raw:
        return None
    if raw.startswith("{"):
        data = json.loads(raw)
        pid = data.get("pid") if isinstance(data, dict) else None
        return int(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None
    return int(raw)


def _is_pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # On Linux containers without an init reaper, exited daemons linger in Z (zombie) state
    proc_status = Path(f"/proc/{pid}/status")
    if proc_status.exists():
        try:
            for line in proc_status.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("State:") and "\tZ" in line:
                    return False
        except Exception:
            pass
    return True


def _is_bridge_process(pid: int, host: str, port: int) -> bool:
    health = check_health(host, port)
    if health is not None:
        return health.get("pid") == pid
    proc_cmdline = Path(f"/proc/{pid}/cmdline")
    if proc_cmdline.exists():
        try:
            parts = [p for p in proc_cmdline.read_bytes().decode("utf-8", errors="ignore").split("\x00") if p]
            joined = " ".join(parts)
            has_script = APP_NAME in joined or "agy-usage-http" in joined
            has_serve = "serve" in parts
            has_port = str(port) in parts or (port == 18766 and "--port" not in parts)
            return has_script and has_serve and has_port
        except Exception:
            return False
    return False


def cmd_serve(args: argparse.Namespace) -> int:
    cache_file, pid_file, _ = endpoint_files(args.host, args.port)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    effective_style = "plain" if args.plain else args.style
    cache = UsageCache(
        ttl_secs=args.ttl,
        instance_id=args.instance_id,
        lang=args.lang,
        style=effective_style,
        agy_bin=args.agy_bin,
        cache_file=cache_file,
        max_stale_secs=args.max_stale,
    )
    server = ReusableThreadingHTTPServer((args.host, args.port), make_handler(cache, os.getpid()))
    _write_private_atomic(
        pid_file,
        json.dumps({"pid": os.getpid(), "host": args.host, "port": args.port, "app": APP_NAME}),
    )
    if args.warm:
        cache.trigger_refresh_async()

    log(
        f"Listening on http://{args.host}:{args.port}/usage "
        f"(ttl={args.ttl}s, max_stale={cache.max_stale_secs}s, lang={args.lang}, "
        f"style={effective_style}, instance={args.instance_id})"
    )

    def handle_term(_signum, _frame) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_term)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        cache.close()
        server.server_close()
        try:
            if pid_file.exists() and _read_pid_record(pid_file) == os.getpid():
                pid_file.unlink()
        except Exception:
            pass
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    if os.name == "nt":
        print(
            "Background daemon management (start/stop/restart) is POSIX-only (macOS/Linux). "
            "On Windows, run `python agy-usage-http.py serve` directly.",
            file=sys.stderr,
        )
        return 1
    if check_health(args.host, args.port):
        print(f"Already running: http://{args.host}:{args.port}/usage")
        return 0
    _, _, log_file = endpoint_files(args.host, args.port)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        os.path.abspath(__file__),
        "serve",
        "--host",
        args.host,
        "--port",
        str(args.port),
        "--ttl",
        str(args.ttl),
        "--max-stale",
        str(args.max_stale),
        "--instance-id",
        args.instance_id,
        "--lang",
        args.lang,
        "--style",
        "plain" if args.plain else args.style,
        "--agy-bin",
        args.agy_bin,
        "--warm",
    ]
    with open(log_file, "a", encoding="utf-8") as log_f:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log_f,
            stderr=log_f,
            start_new_session=True,
            close_fds=True,
        )
    for _ in range(30):
        if check_health(args.host, args.port):
            print(f"Started in background: http://{args.host}:{args.port}/usage")
            return 0
        time.sleep(0.1)
    print(f"Failed to start. Check log: {log_file}", file=sys.stderr)
    return 1


def cmd_stop(args: argparse.Namespace) -> int:
    if os.name == "nt":
        print(
            "Background daemon management (start/stop/restart) is POSIX-only (macOS/Linux). "
            "Stop your foreground `serve` process with Ctrl+C.",
            file=sys.stderr,
        )
        return 1
    _, pid_file, _ = endpoint_files(args.host, args.port)
    if not pid_file.exists():
        print("No PID file found (service may not be running).")
        return 0
    pid: int | None = None
    try:
        pid = _read_pid_record(pid_file)
        if pid is None:
            pid_file.unlink(missing_ok=True)
            print("Cleaned invalid PID file.")
            return 0
        if not _is_pid_alive(pid):
            if _read_pid_record(pid_file) == pid:
                pid_file.unlink(missing_ok=True)
            print("Process already exited; cleaned stale PID file.")
            return 0
        if not _is_bridge_process(pid, args.host, args.port):
            print(
                f"Refusing to kill PID {pid}: does not match running {APP_NAME} on {args.host}:{args.port}. "
                f"Remove stale {pid_file} if needed.",
                file=sys.stderr,
            )
            return 1
        os.kill(pid, signal.SIGTERM)
        for _ in range(50):
            if not _is_pid_alive(pid):
                if pid_file.exists() and _read_pid_record(pid_file) == pid:
                    pid_file.unlink(missing_ok=True)
                print(f"Stopped (PID {pid}).")
                return 0
            time.sleep(0.1)
        print(f"Timed out waiting for PID {pid} to exit.", file=sys.stderr)
        return 1
    except ProcessLookupError:
        if pid is not None and pid_file.exists() and _read_pid_record(pid_file) == pid:
            pid_file.unlink(missing_ok=True)
        print("Process already exited; cleaned stale PID file.")
        return 0
    except Exception as exc:
        print(f"Failed to stop: {exc}", file=sys.stderr)
        return 1


def cmd_status(args: argparse.Namespace) -> int:
    health = check_health(args.host, args.port)
    if health:
        print(
            json.dumps(
                {"running": True, "url": f"http://{args.host}:{args.port}/usage", **health},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    print(json.dumps({"running": False, "url": f"http://{args.host}:{args.port}/usage"}, indent=2))
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="T3 Code HTTP usage-limit source for Antigravity (agy)")
    parser.add_argument("action", nargs="?", default="status", choices=["start", "stop", "restart", "status", "serve"])
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--ttl", type=int, default=DEFAULT_TTL_SECS, help="Cache cooldown in seconds (default: 300)")
    parser.add_argument(
        "--max-stale",
        type=int,
        default=DEFAULT_MAX_STALE_SECS,
        help="Maximum stale snapshot age in seconds before returning 503 (default: 1800)",
    )
    parser.add_argument("--instance-id", default=DEFAULT_INSTANCE_ID, help="T3 providerInstanceId (default: antigravity)")
    parser.add_argument("--lang", choices=["en", "zh"], default=DEFAULT_LANG, help="Window label language (default: en)")
    parser.add_argument(
        "--style",
        choices=list(VALID_STYLES),
        default=DEFAULT_STYLE,
        help="Display style: plain (default, minimalist iOS-native + desktop purple bar), bars, dots, lines, theme, or native (for the native-look theme)",
    )
    parser.add_argument("--plain", action="store_true", help="Alias for --style plain")
    parser.add_argument("--agy-bin", default="agy", help="Path to agy executable (default: agy)")
    parser.add_argument("--warm", action="store_true", help="Warm cache once on startup")
    args = parser.parse_args()

    effective_ttl = max(30, args.ttl)
    if args.action in ("serve", "start", "restart") and args.max_stale < effective_ttl:
        print(
            f"Error: --max-stale ({args.max_stale}s) must be >= effective --ttl ({effective_ttl}s).",
            file=sys.stderr,
        )
        return 2

    if args.action == "serve":
        return cmd_serve(args)
    if args.action == "start":
        return cmd_start(args)
    if args.action == "stop":
        return cmd_stop(args)
    if args.action == "restart":
        rc = cmd_stop(args)
        if rc != 0:
            return rc
        return cmd_start(args)
    return cmd_status(args)


if __name__ == "__main__":
    sys.exit(main())
