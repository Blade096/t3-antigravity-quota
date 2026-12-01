#!/usr/bin/env python3
"""Pretty terminal viewer for Antigravity (agy) quota."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from datetime import datetime, timezone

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

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

WINDOW_META = {
    "en": {"5h": ("5-Hour", 1), "weekly": ("Weekly", 2), "daily": ("Daily", 1), "monthly": ("Monthly", 3)},
    "zh": {"5h": ("5小时", 1), "weekly": ("每周", 2), "daily": ("每日", 1), "monthly": ("每月", 3)},
}

GROUP_META = {
    "gemini models": ("Gemini Models", 1),
    "claude and gpt models": ("Claude & GPT Models", 2),
}


def display_width(text: str) -> int:
    clean = ANSI_RE.sub("", text)
    return sum(2 if unicodedata.east_asian_width(ch) in ("F", "W") else 1 for ch in clean)


def pad_right(text: str, width: int) -> str:
    return text + (" " * max(0, width - display_width(text)))


def pad_left(text: str, width: int) -> str:
    return (" " * max(0, width - display_width(text))) + text


def format_reset(iso_str: object, lang: str) -> tuple[bool, str, str]:
    if not isinstance(iso_str, str) or not iso_str.strip():
        return True, "", ""
    raw = iso_str.strip()
    try:
        dt = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt.year <= 1970:
            return True, "", ""
        local_dt = dt.astimezone()
        utc_dt = dt.astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        return True, "", ""

    diff_sec = int((utc_dt - datetime.now(timezone.utc)).total_seconds())
    if diff_sec <= 0:
        countdown = "即将重置" if lang == "zh" else "soon"
    else:
        days, rem = divmod(diff_sec, 86400)
        hours, rem = divmod(rem, 3600)
        mins = rem // 60
        suffix = "后" if lang == "zh" else ""
        if days > 0:
            countdown = f"{days}d {hours}h{suffix}"
        elif hours > 0:
            countdown = f"{hours}h {mins}m{suffix}"
        else:
            countdown = f"{max(1, mins)}m{suffix}"
    return False, local_dt.strftime("%m-%d %H:%M"), countdown


def run_agy_usage(agy_bin: str, show_spinner: bool, lang: str) -> tuple[int, str, str, float]:
    clean_env = {k: v for k, v in os.environ.items() if k not in UNSET_ENV_KEYS}
    stop_evt = threading.Event()
    spinner_thread = None

    if show_spinner:
        msg = "正在查询 Antigravity 额度..." if lang == "zh" else "Fetching Antigravity quota..."

        def spin() -> None:
            frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
            idx = 0
            while not stop_evt.is_set():
                sys.stderr.write(f"\r\033[2m{frames[idx % len(frames)]} {msg}\033[0m")
                sys.stderr.flush()
                idx += 1
                stop_evt.wait(0.08)
            sys.stderr.write("\r\033[2K")
            sys.stderr.flush()

        spinner_thread = threading.Thread(target=spin, daemon=True)
        spinner_thread.start()

    t0 = time.time()
    try:
        proc = subprocess.run(
            [agy_bin, "--print", "/usage", "--output-format", "json", "--log-file", os.devnull],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or "", time.time() - t0
    finally:
        stop_evt.set()
        if spinner_thread is not None:
            spinner_thread.join(timeout=1.0)


def parse_groups(stdout: str, lang: str) -> list[dict]:
    doc = json.loads(stdout)
    if not isinstance(doc, dict):
        raise ValueError("unexpected JSON root (expected object)")
    cmd_obj = doc.get("command")
    data_obj = cmd_obj.get("data") if isinstance(cmd_obj, dict) else None
    raw_groups = data_obj.get("groups") if isinstance(data_obj, dict) else None
    if not isinstance(raw_groups, list):
        return []
    w_map = WINDOW_META.get(lang, WINDOW_META["en"])
    groups = []
    for grp in raw_groups:
        if not isinstance(grp, dict):
            continue
        raw_name = str(grp.get("name") or "").strip()
        g_name, g_order = GROUP_META.get(raw_name.lower(), (raw_name, 99))
        raw_buckets = grp.get("buckets")
        if not isinstance(raw_buckets, list):
            continue
        buckets = []
        for b in raw_buckets:
            if not isinstance(b, dict):
                continue
            raw_frac = b.get("remaining_fraction")
            if isinstance(raw_frac, bool) or raw_frac is None:
                continue
            try:
                frac_val = float(raw_frac)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(frac_val):
                continue
            rem_pct = int(round(max(0.0, min(100.0, frac_val * 100.0))))
            w_key = str(b.get("window") or "other").lower()
            w_label, w_order = w_map.get(w_key, (str(b.get("name") or w_key), 99))
            inactive, local_time, countdown = format_reset(b.get("reset_time"), lang)
            buckets.append(
                {
                    "label": w_label,
                    "order": w_order,
                    "remainingPct": rem_pct,
                    "inactive": inactive,
                    "localTime": local_time,
                    "countdown": countdown,
                }
            )
        buckets.sort(key=lambda item: (item["order"], item["label"]))
        if buckets:
            groups.append({"name": g_name, "order": g_order, "buckets": buckets})
    groups.sort(key=lambda item: (item["order"], item["name"]))
    return groups


def render_box(groups: list[dict], elapsed: float, use_color: bool, lang: str) -> str:
    def c(code: str, text: str) -> str:
        if not use_color or not code:
            return text
        return f"\033[{code}m{text}\033[0m"

    bar_width = 20
    inner_width = 62

    def pct_color(pct: float) -> str:
        return "32" if pct >= 50 else ("33" if pct >= 20 else "31")

    def make_bar(pct: float) -> str:
        filled = int(round(max(0.0, min(100.0, pct)) / 100.0 * bar_width))
        return c(pct_color(pct), "█" * filled) + c("2", "░" * (bar_width - filled))

    def row(content: str) -> str:
        return c("2", "│") + pad_right(content, inner_width) + c("2", "│")

    top = c("2", "╭" + "─" * inner_width + "╮")
    sep = c("2", "├" + "─" * inner_width + "┤")
    bot = c("2", "╰" + "─" * inner_width + "╯")

    title = "Antigravity 额度" if lang == "zh" else "Antigravity Quota"
    now_str = datetime.now().astimezone().strftime("%H:%M:%S %Z")
    left_hdr = "  " + c("1", title)
    right_hdr = c("2", f"{now_str} · {elapsed:.1f}s") + "  "
    hdr_gap = max(1, inner_width - display_width(left_hdr) - display_width(right_hdr))
    lines = [top, row(left_hdr + (" " * hdr_gap) + right_hdr)]

    unused_text = "尚未使用" if lang == "zh" else "unused"
    for g in groups:
        lines.append(sep)
        lines.append(row("  " + c("1", g["name"])))
        for b in g["buckets"]:
            pct = b["remainingPct"]
            lbl = pad_right(b["label"], 7)
            bar = make_bar(pct)
            pct_str = pad_left(c(f"1;{pct_color(pct)}", f"{pct}%"), 4)
            if b["inactive"]:
                reset_str = c("2", unused_text)
            else:
                reset_str = c("2", b["localTime"]) + " " + c("36", f"({b['countdown']})")
            lines.append(row(f"    {lbl} {bar} {pct_str}  {reset_str}"))

    lines.append(bot)
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Pretty terminal viewer for Antigravity quota")
    parser.add_argument("--lang", choices=["en", "zh"], default="en")
    parser.add_argument("--raw", action="store_true", help="Print raw JSON from agy")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--color", action="store_true")
    parser.add_argument("--agy-bin", default="agy")
    args = parser.parse_args()

    use_color = args.color or (not args.no_color and not os.environ.get("NO_COLOR") and sys.stdout.isatty())
    show_spinner = sys.stderr.isatty() and not args.raw

    try:
        rc, stdout, stderr, elapsed = run_agy_usage(args.agy_bin, show_spinner, args.lang)
    except FileNotFoundError:
        sys.stderr.write("Error: `agy` not found in PATH.\n")
        return 1
    except subprocess.TimeoutExpired:
        sys.stderr.write("Error: `agy /usage` timed out (>60s).\n")
        return 1

    if args.raw:
        print((stdout or stderr).strip())
        return rc

    if rc != 0:
        sys.stderr.write(((stdout or "") + "\n" + (stderr or "")).strip() + "\n")
        return rc

    try:
        groups = parse_groups(stdout, args.lang)
    except Exception as exc:
        sys.stderr.write(f"Failed to parse agy output: {exc}\n")
        return 1

    if not groups:
        sys.stderr.write("No quota windows found in `agy /usage` output. Run with `--raw` to inspect.\n")
        return 1

    print(render_box(groups, elapsed=elapsed, use_color=use_color, lang=args.lang))
    return 0


if __name__ == "__main__":
    sys.exit(main())
