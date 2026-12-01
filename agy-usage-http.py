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
import json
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
DEFAULT_INSTANCE_ID = os.environ.get("AGY_PROVIDER_INSTANCE_ID", "antigravity")
DEFAULT_LANG = os.environ.get("AGY_USAGE_LANG", "en").lower()
AUTH_TOKEN = os.environ.get("AGY_USAGE_TOKEN", "").strip()

CACHE_DIR = Path.home() / ".cache"
CACHE_FILE = CACHE_DIR / "agy-usage-http.json"
PID_FILE = CACHE_DIR / "agy-usage-http.pid"
LOG_FILE = CACHE_DIR / "agy-usage-http.log"

UNSET_ENV_KEYS = (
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
        "5h": ("five_hour", "session", "5-Hour", 300, 1),
        "five hour limit remaining": ("five_hour", "session", "5-Hour", 300, 1),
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
    "gemini models": ("gemini", "✦ Gemini Models", 1),
    "claude and gpt models": ("claude_gpt", "◈ Claude & GPT Models", 2),
}


def make_unicode_bar(remaining_pct: float, segments: int = 10) -> str:
    pct = max(0.0, min(100.0, remaining_pct))
    fill_ch = "🟩" if pct >= 50 else ("🟨" if pct >= 20 else "🟥")
    filled = int(round(pct / 100.0 * segments))
    if pct < 100.0 and filled == segments:
        filled = segments - 1
    elif pct > 0.0 and filled == 0:
        filled = 1
    return (fill_ch * filled) + ("⬜" * (segments - filled))


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    print(f"[{ts}] {msg}", flush=True)


def parse_reset_iso(raw_reset: str | None) -> str | None:
    if not raw_reset:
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
        naive = datetime.strptime(f"{dt_part}:{sec_part}", "%Y-%m-%d %H:%M:%S")
        tz_upper = tz_part.upper()
        if tz_upper in TZ_OFFSETS:
            tzinfo = timezone(timedelta(hours=TZ_OFFSETS[tz_upper]))
        elif re.match(r"^[+-]\d{2}:?\d{2}$", tz_part):
            sign = 1 if tz_part[0] == "+" else -1
            digits = tz_part[1:].replace(":", "")
            tzinfo = timezone(timedelta(hours=sign * int(digits[:2]), minutes=sign * int(digits[2:])))
        else:
            tzinfo = timezone.utc
        dt = naive.replace(tzinfo=tzinfo)

    if dt.year <= 1970:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "other"


def apply_pace_marker(bar: str, resets_at: str | None, window_mins: int | None) -> str:
    """Encode remaining-time pace (1..19 / 20) directly into the 10 emoji squares.

    Every character stays an Emoji_Presentation=Yes square (🟩🟨🟥⬜⬛🟦🟪🟫) so
    Blink/HarfBuzz keeps all 10 characters in a single shaping run on macOS,
    Windows, and Linux, ligaturing into one atomic COLRv0 bar + pace tick.
    """
    if not resets_at or not window_mins or window_mins <= 0:
        return bar
    try:
        reset_dt = datetime.fromisoformat(resets_at.replace("Z", "+00:00"))
    except ValueError:
        return bar
    secs_left = (reset_dt - datetime.now(timezone.utc)).total_seconds()
    window_secs = window_mins * 60.0
    if secs_left <= 0 or secs_left > window_secs * 1.05:
        return bar
    frac = min(1.0, secs_left / window_secs)
    pace_step = max(1, min(19, int(round(frac * 20))))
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


def format_window_obj(
    g_slug: str,
    raw_window: str,
    remaining_pct: float,
    raw_reset: str | None,
    lang: str,
    plain_labels: bool,
) -> tuple[int, dict]:
    w_map = WINDOW_LABELS.get(lang, WINDOW_LABELS["en"])
    w_key = raw_window.lower().strip()
    w_slug, w_kind, w_label, w_mins, w_order = w_map.get(
        w_key, (slugify(raw_window), "other", raw_window, None, 99)
    )

    clamped_rem = max(0.0, min(100.0, remaining_pct))
    used_pct = round(100.0 - clamped_rem)
    rem_display = int(round(clamped_rem))
    resets_at = parse_reset_iso(raw_reset)

    if plain_labels:
        label = w_label
    else:
        bar = apply_pace_marker(make_unicode_bar(clamped_rem), resets_at, w_mins)
        label = f"{bar}{w_label}\n{rem_display}%"

    window_obj: dict = {
        "id": f"{g_slug}_{w_slug}",
        "kind": w_kind,
        "label": label,
        "usedPercent": int(used_pct),
    }
    if resets_at:
        window_obj["resetsAt"] = resets_at
    if w_mins is not None:
        window_obj["windowDurationMins"] = w_mins
    return w_order, window_obj


def parse_json_usage_to_accounts(
    stdout: str, instance_id: str, lang: str, plain_labels: bool
) -> list[dict] | None:
    try:
        doc = json.loads(stdout)
    except json.JSONDecodeError:
        return None

    groups_raw = ((doc.get("command") or {}).get("data") or {}).get("groups")
    if not isinstance(groups_raw, list) or not groups_raw:
        return None

    accounts_tuples: list[tuple[int, dict]] = []
    for grp in groups_raw:
        raw_group = str(grp.get("name") or "").strip()
        buckets = grp.get("buckets") or []
        if not raw_group or not buckets:
            continue

        g_slug, g_label, g_order = GROUP_SPEC.get(
            raw_group.lower(), (slugify(raw_group), raw_group, 99)
        )
        win_tuples: list[tuple[int, dict]] = []
        for b in buckets:
            frac = b.get("remaining_fraction")
            if frac is None:
                continue
            rem_pct = float(frac) * 100.0
            raw_win = str(b.get("window") or b.get("name") or "other")
            win_tuples.append(
                format_window_obj(g_slug, raw_win, rem_pct, b.get("reset_time"), lang, plain_labels)
            )
        if not win_tuples:
            continue
        win_tuples.sort(key=lambda item: (item[0], item[1]["id"]))
        acct: dict = {
            "id": f"antigravity-{g_slug}",
            "label": g_label,
            "windows": [w for _, w in win_tuples],
        }
        if instance_id:
            acct["providerInstanceId"] = instance_id
        accounts_tuples.append((g_order, acct))

    if not accounts_tuples:
        return None
    accounts_tuples.sort(key=lambda item: (item[0], item[1]["id"]))
    return [a for _, a in accounts_tuples]


def parse_text_usage_to_accounts(
    stdout: str, instance_id: str, lang: str, plain_labels: bool
) -> list[dict]:
    groups_map: dict[str, dict] = {}
    for line in stdout.splitlines():
        line = line.strip()
        if not line or line.lower().startswith("quota"):
            continue

        raw_group = raw_window = raw_reset = None
        remaining_pct = None

        if "\t" in line:
            parts = [p.strip() for p in line.split("\t") if p.strip()]
            if len(parts) >= 4 and parts[2].endswith("%"):
                try:
                    remaining_pct = float(parts[2].rstrip("%"))
                    raw_group, raw_window, raw_reset = parts[0], parts[1], parts[3]
                except ValueError:
                    remaining_pct = None

        if remaining_pct is None:
            m = QUOTA_LINE_RE.match(line)
            if not m:
                continue
            raw_group = m.group("group").strip()
            raw_window = m.group("window").strip()
            remaining_pct = float(m.group("pct"))
            raw_reset = m.group("reset").strip()

        g_slug, g_label, g_order = GROUP_SPEC.get(
            raw_group.lower(), (slugify(raw_group), raw_group, 99)
        )
        w_order, window_obj = format_window_obj(
            g_slug, raw_window, remaining_pct, raw_reset, lang, plain_labels
        )

        if g_slug not in groups_map:
            groups_map[g_slug] = {
                "order": g_order,
                "id": f"antigravity-{g_slug}",
                "label": g_label,
                "windows": [],
            }
        groups_map[g_slug]["windows"].append((w_order, window_obj))

    accounts: list[dict] = []
    for g in sorted(groups_map.values(), key=lambda item: (item["order"], item["id"])):
        windows = [w for _, w in sorted(g["windows"], key=lambda item: (item[0], item[1]["id"]))]
        acct: dict = {
            "id": g["id"],
            "label": g["label"],
            "windows": windows,
        }
        if instance_id:
            acct["providerInstanceId"] = instance_id
        accounts.append(acct)
    return accounts


class UsageCache:
    def __init__(
        self,
        ttl_secs: int,
        instance_id: str,
        lang: str,
        plain_labels: bool,
        agy_bin: str,
    ) -> None:
        self.ttl_secs = max(30, ttl_secs)
        self.instance_id = instance_id
        self.lang = lang
        self.plain_labels = plain_labels
        self.agy_bin = agy_bin
        self._lock = threading.Lock()
        self._refreshing = False
        self._refresh_done = threading.Event()
        self._refresh_done.set()
        self._payload: dict | None = None
        self._fetched_at: float = 0.0
        self._last_error: str | None = None
        self._load_disk_cache()

    def _build_payload(self, accounts: list[dict]) -> dict:
        return {"version": 1, "accounts": accounts}

    def _load_disk_cache(self) -> None:
        try:
            if not CACHE_FILE.exists():
                return
            data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            payload = data.get("payload")
            fetched_at = float(data.get("fetchedAt", 0.0))
            if isinstance(payload, dict) and payload.get("version") == 1 and payload.get("accounts"):
                self._payload = payload
                self._fetched_at = fetched_at
                log(f"Loaded warm cache from {CACHE_FILE}")
        except Exception as exc:
            log(f"Ignore unreadable cache file: {exc}")

    def _save_disk_cache(self, payload: dict, fetched_at: float) -> None:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = CACHE_FILE.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"fetchedAt": fetched_at, "payload": payload}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(CACHE_FILE)
        except Exception as exc:
            log(f"Failed writing cache file: {exc}")

    def _run_refresh(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k not in UNSET_ENV_KEYS}
        t0 = time.time()
        try:
            proc = subprocess.run(
                [self.agy_bin, "--print", "/usage", "--output-format", "json", "--log-file", os.devnull],
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            accounts = None
            if proc.returncode == 0 and proc.stdout:
                accounts = parse_json_usage_to_accounts(
                    proc.stdout, self.instance_id, self.lang, self.plain_labels
                )
                if not accounts:
                    # Fallback if CLI returned text or response string inside JSON
                    try:
                        resp_text = json.loads(proc.stdout).get("response", "")
                    except Exception:
                        resp_text = proc.stdout
                    accounts = parse_text_usage_to_accounts(
                        resp_text, self.instance_id, self.lang, self.plain_labels
                    )

            if proc.returncode == 0 and accounts:
                payload = self._build_payload(accounts)
                now = time.time()
                with self._lock:
                    self._payload = payload
                    self._fetched_at = now
                    self._last_error = None
                self._save_disk_cache(payload, now)
                total_windows = sum(len(a["windows"]) for a in accounts)
                log(f"Refreshed agy quota ({len(accounts)} groups, {total_windows} windows) in {now - t0:.1f}s")
            else:
                err = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                with self._lock:
                    self._last_error = err or f"agy exited with {proc.returncode}"
                log(f"agy refresh failed: {self._last_error}")
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
            log(f"agy refresh exception: {exc}")
        finally:
            with self._lock:
                self._refreshing = False
                self._refresh_done.set()

    def trigger_refresh_async(self) -> threading.Event:
        with self._lock:
            if not self._refreshing:
                self._refreshing = True
                self._refresh_done.clear()
                threading.Thread(target=self._run_refresh, daemon=True).start()
            return self._refresh_done

    def get_snapshot(
        self, force_refresh: bool = False, cold_wait_secs: float = 12.0
    ) -> tuple[dict | None, dict]:
        now = time.time()
        with self._lock:
            has_cache = self._payload is not None
            age = now - self._fetched_at if has_cache else None
            stale = (not has_cache) or (age is not None and age >= self.ttl_secs)

        if force_refresh or stale:
            evt = self.trigger_refresh_async()
            if not has_cache or force_refresh:
                evt.wait(timeout=cold_wait_secs)

        with self._lock:
            meta = {
                "cached": self._payload is not None,
                "refreshing": self._refreshing,
                "ageSeconds": round(time.time() - self._fetched_at, 1) if self._payload else None,
                "ttlSeconds": self.ttl_secs,
                "lastError": self._last_error,
            }
            return self._payload, meta


def make_handler(cache: UsageCache):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            return

        def _send_json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _check_auth(self) -> bool:
            if not AUTH_TOKEN:
                return True
            return self.headers.get("Authorization", "") == f"Bearer {AUTH_TOKEN}"

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/health":
                _, meta = cache.get_snapshot(force_refresh=False, cold_wait_secs=0.0)
                self._send_json({"ok": True, "app": APP_NAME, **meta})
                return

            if parsed.path in ("/", "/usage", "/v1/usage"):
                if not self._check_auth():
                    self._send_json({"error": "unauthorized"}, status=401)
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                force = qs.get("refresh", ["0"])[0] in ("1", "true", "yes")
                payload, meta = cache.get_snapshot(force_refresh=force, cold_wait_secs=12.0)
                if payload is None:
                    self._send_json(
                        {"error": meta.get("lastError") or "Quota cache warming up, retry shortly."},
                        status=503,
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
            if data.get("ok") and data.get("app") == APP_NAME:
                return data
    except Exception:
        return None
    return None


def cmd_serve(args: argparse.Namespace) -> int:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    cache = UsageCache(
        ttl_secs=args.ttl,
        instance_id=args.instance_id,
        lang=args.lang,
        plain_labels=args.plain,
        agy_bin=args.agy_bin,
    )
    if args.warm:
        cache.trigger_refresh_async()

    server = ReusableThreadingHTTPServer((args.host, args.port), make_handler(cache))
    log(
        f"Listening on http://{args.host}:{args.port}/usage "
        f"(ttl={args.ttl}s, lang={args.lang}, instance={args.instance_id})"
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
        server.server_close()
        try:
            if PID_FILE.exists() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
                PID_FILE.unlink()
        except Exception:
            pass
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    if check_health(args.host, args.port):
        print(f"Already running: http://{args.host}:{args.port}/usage")
        return 0
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    log_f = open(LOG_FILE, "a", encoding="utf-8")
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
        "--instance-id",
        args.instance_id,
        "--lang",
        args.lang,
        "--agy-bin",
        args.agy_bin,
        "--warm",
    ]
    if args.plain:
        cmd.append("--plain")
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
    print(f"Failed to start. Check log: {LOG_FILE}", file=sys.stderr)
    return 1


def cmd_stop(args: argparse.Namespace) -> int:
    if not PID_FILE.exists():
        print("No PID file found (service may not be running).")
        return 0
    try:
        pid = int(PID_FILE.read_text(encoding="utf-8").strip())
        os.kill(pid, signal.SIGTERM)
        for _ in range(30):
            try:
                os.kill(pid, 0)
                time.sleep(0.1)
            except ProcessLookupError:
                break
        print(f"Stopped (PID {pid}).")
        return 0
    except ProcessLookupError:
        PID_FILE.unlink(missing_ok=True)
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
    parser.add_argument("--instance-id", default=DEFAULT_INSTANCE_ID, help="T3 providerInstanceId (default: antigravity)")
    parser.add_argument("--lang", choices=["en", "zh"], default=DEFAULT_LANG, help="Window label language (default: en)")
    parser.add_argument("--plain", action="store_true", help="Plain labels without Unicode meter blocks")
    parser.add_argument("--agy-bin", default="agy", help="Path to agy executable (default: agy)")
    parser.add_argument("--warm", action="store_true", help="Warm cache once on startup")
    args = parser.parse_args()

    if args.action == "serve":
        return cmd_serve(args)
    if args.action == "start":
        return cmd_start(args)
    if args.action == "stop":
        return cmd_stop(args)
    if args.action == "restart":
        cmd_stop(args)
        return cmd_start(args)
    return cmd_status(args)


if __name__ == "__main__":
    sys.exit(main())
