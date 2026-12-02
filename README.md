# t3-antigravity-quota

Show **Google Antigravity (`agy`)** subscription quotas inside **T3 Code's native `Usage → Limits`** page — with **zero T3 source patches**, **zero OAuth token extraction**, and an optional T3 theme that restores the original `#8c7bd1` pooled progress-bar look (light & dark).

![Light Mode Preview](docs/preview-light.png)
![Dark Mode Preview](docs/preview-dark.png)

## Why this exists

After [pingdotgg/t3code#43026](https://github.com/pingdotgg/t3code/pull/43026) removed direct polling of Google's internal quota APIs, Antigravity accounts no longer appear in `Usage → Limits`.

T3 Code supports custom **HTTP quota sources** (`Settings → Providers → Usage providers → Add HTTP source`, `version: 1` JSON). This repo pairs two small, self-hosted pieces:

1. **`agy-usage-http.py`** — A zero-dependency Python 3 local HTTP bridge (`127.0.0.1:18766/usage`) that invokes only the official CLI command:
   ```bash
   agy --print /usage --output-format json --log-file /dev/null
   ```
   - **Zero token extraction / no private endpoints**: never reads OAuth tokens, keyrings, or internal Google URLs.
   - **Strict cooldown & no internal polling timer**: `agy-usage-http.py` has no background polling loop of its own. `start` warms the cache once on launch; thereafter it only invokes `agy` when `/usage` is requested (by T3 Limits, startup/config reload, or T3 background activity) and the snapshot is older than `--ttl` (default **300s / 5 min**), with exponential backoff on consecutive failures. *(Do not save `?refresh=1` in your T3 source URL — that query flag is for manual one-off refreshes only and intentionally bypasses both TTL and failure backoff.)*
   - **Stale-while-revalidate with timeout & expiry bounds**: serves warm cached snapshots in `<2ms` while refreshing asynchronously, caps cold-request waits at **8s** (below T3's 10s HTTP timeout, returning `503` + `Retry-After` if still warming up), and stops serving snapshots older than `--max-stale` (default **1800s / 30 min**) if refreshes keep failing.
2. **Optional T3 Theme (`themes/t3-default-antigravity.json`)** — Works directly on the **exact same default `http://127.0.0.1:18766/usage` endpoint** with zero extra flags. Without the theme (e.g., on T3 iOS mobile or stock desktop), the bridge renders minimalist native-style labels (`5-hour` / `Weekly` or `5小时` / `每周`) prefixed with a single zero-width Unicode Variation Selector (`U+E0100..U+E01DB`, exact `0px` on iOS/stock). When you import this single universal theme, a **single fluid Variable `COLRv0` + dual-palette `CPAL` + `GSUB` WOFF font** (`scripts/build-themes.mjs`, `~22 KB` total CSS — plus one compact `<480px` fallback) upgrades the exact same response into T3's `#8c7bd1` purple progress bars (135° spent-share hatching, 6px pace cutout + 2px vertical tick, seamless continuous width from `480px` to `1546px+`, Light/Dark support) **without overriding any letter or digit glyph** — every character 100% inherits whatever UI font you configure in T3 Code.
3. **Bonus `agyu.py`** — A pretty terminal box viewer for quick checks from any shell.

> **Policy note:** Section 6 of the [Antigravity Additional Terms](https://antigravity.google/terms) permits invoking the unmodified `agy` CLI in headless mode (and Google Antigravity DevRel explicitly confirmed `agy -p "/usage" --output-format json` in [pingdotgg/t3code#43955](https://github.com/pingdotgg/t3code/issues/43955)), while direct OAuth token extraction against `cloudcode-pa` remains prohibited. This project is an unofficial, opt-in local utility with on-demand caching and zero idle polling until T3 Code ships built-in support.

---

## Quick Start (3 Steps)

### 1. Sign in to the standalone `agy` CLI (`>= 1.1.11`)

Make sure you have **`agy` CLI `>= 1.1.11`** installed and signed in on the **same machine where your target T3 Code server runs** (older `agy` versions treated `-p /usage` as a regular prompt). It uses your normal `~/.gemini/antigravity-cli` sign-in, separate from T3's isolated ACP profile:

```bash
# macOS / Linux
agy --print /usage --output-format json --log-file /dev/null

# Windows PowerShell
agy --print /usage --output-format json --log-file NUL
```

Verify the JSON contains `command.data.groups` with `remaining_fraction` buckets and `usage.total_tokens: 0`. If prompted to sign in, run `agy` interactively once and complete OAuth sign-in.

> **Multi-account note:** `--instance-id` only controls which T3 provider instance the HTTP source attaches to in UI; the quota numbers always come from whichever Google account is signed into the standalone `agy` CLI on that server.

### 2. Start the local HTTP bridge

Run the bridge on the **same host/environment as the T3 Code server** that will fetch the HTTP source (for remote/linked T3 environments, `127.0.0.1:18766` resolves to that remote environment's loopback):

```bash
# macOS / Linux (POSIX background daemon; warms cache once on startup)
python3 agy-usage-http.py start              # English labels (default)
python3 agy-usage-http.py start --lang zh    # Chinese labels (5小时 / 每周)

# Windows (run in foreground; start/stop/restart daemon commands are POSIX-only)
python agy-usage-http.py serve --warm
```

Verify it responds with `version: 1` JSON:

```bash
curl -s http://127.0.0.1:18766/usage
```

Manage the background process on macOS / Linux anytime:

```bash
python3 agy-usage-http.py status
python3 agy-usage-http.py restart
python3 agy-usage-http.py stop
```

### 3. Add it in T3 Code

1. Open **Settings → Providers → Usage providers → Add HTTP source** (`设置 → 提供商 → 用量数据提供方 → 添加 HTTP 来源`).
2. Fill in:
   - **URL**: `http://127.0.0.1:18766/usage`
   - **Bearer Token**: *(leave blank unless you set `AGY_USAGE_TOKEN`)*
   - **Label**: `Antigravity`
3. *(Optional)* To upgrade desktop/web to the `#8c7bd1` fluid purple progress-bar UI shown in the screenshots above — while keeping iOS mobile and stock-theme views as clean minimalist native labels (`5-hour` / `Weekly`) and keeping **100% of text/numbers in your own T3 UI font** — simply import [`themes/t3-default-antigravity.json`](themes/t3-default-antigravity.json) using the **exact same URL**. Both Light and Dark modes are supported automatically.

   > Optional query overrides (`?style=plain`, `?style=bars`, `?style=dots`, `?style=lines`, `?lang=en|zh`) also work live without restarting the bridge and share the same cached snapshot.

---

## Options

| Flag / Env Var | Default | Description |
| --- | --- | --- |
| `--port` / `AGY_USAGE_HTTP_PORT` | `18766` | HTTP port (binds `127.0.0.1` by default; non-default host/port uses separate PID/cache files) |
| `--ttl` / `AGY_USAGE_TTL_SECS` | `300` | Minimum cooldown between `agy` refreshes (seconds) |
| `--max-stale` / `AGY_USAGE_MAX_STALE_SECS` | `1800` | Max age (seconds) to keep serving a cached snapshot when refreshes fail before returning `503` |
| `--instance-id` / `AGY_PROVIDER_INSTANCE_ID` | `antigravity` | T3 `providerInstanceId` to attach the card to (does not switch `agy` login) |
| `--lang` / `AGY_USAGE_LANG` | `en` | Window labels: `en` or `zh` (also overridable per-request via `?lang=`) |
| `--style` / `AGY_USAGE_STYLE` | `plain` | Display style: `plain` (default, minimalist iOS-native labels + invisible `U+E0100..U+E01DB` desktop bar state), `bars` (`■■■■■■■■■□`), `dots` (`●●●●●●●●●○`), `lines` (`━━━━━━━━━─`), or `theme` (flat single-account cards); overridable per-request via `?style=` |
| `--plain` | `false` | Alias for `--style plain` |
| `--agy-bin` | `agy` | Custom path to the `agy` binary |
| `AGY_USAGE_TOKEN` | *(empty)* | Optional Bearer token required on `/usage` `Authorization` header |

---

## Bonus: Terminal Viewer (`agyu.py`)

```bash
python3 agyu.py           # English, theme-adaptive ANSI colors
python3 agyu.py --lang zh # Chinese labels
python3 agyu.py --raw     # Raw JSON from agy
```

```text
╭──────────────────────────────────────────────────────────────╮
│  Antigravity Quota                      16:34:05 CST · 6.2s  │
├──────────────────────────────────────────────────────────────┤
│  Gemini Models                                               │
│    5-Hour  █████████████████░░░  86%  12-01 19:06 (2h 22m)   │
│    Weekly  ███████████████████░  93%  12-08 14:06 (6d 16h)   │
├──────────────────────────────────────────────────────────────┤
│  Claude & GPT Models                                         │
│    5-Hour  ████████████████████ 100%  unused                 │
│    Weekly  ████████████████████ 100%  unused                 │
╰──────────────────────────────────────────────────────────────╯
```

---

## Rebuilding / Auditing the Embedded Fonts

The theme embeds just **2 small bar-only WOFF fonts** — one fluid **Variable `COLRv0` + dual-palette `CPAL` + `GSUB`** desktop font (`~6 KB`, driven by CSS `font-variation-settings: "BARW" tan(atan2(100cqi - 146px, 1px))` for seamless width adaptation across `480px..1546px+`) and one dual-palette compact fallback (`~4.8 KB` for `<480px`), totaling **`~22 KB` CSS / `~28 KB` JSON** (well within T3's 100K-char CSS limit and 256 KiB import limit). Every byte is reproducibly generated from source with zero dependencies and zero third-party font files:

```bash
node scripts/build-themes.mjs
```

### Caveat on Theme CSS

Because T3 Code's public `Usage → Limits` HTTP card DOM does not currently expose a source-ID attribute, the theme CSS matches HTTP quota cards whose first account group has 2+ windows (`section.space-y-3.rounded-xl.border.p-4`). By design, the embedded fonts only map invisible state codepoints (`U+E0100..U+E01DB`) and bar characters (`■`/`□`, `●`/`○`, `━`/`─`, `█`/`░`, etc.), never overriding any letter or digit glyph, so all text and numbers always match your configured T3 UI font. If a future T3 Code update changes those classes — or adds native pooled bars for `kind: "http"` sources — simply switch back to the stock T3 theme and keep running `agy-usage-http.py` as-is.

## License

MIT
