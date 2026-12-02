# t3-antigravity-quota

Show **Google Antigravity (`agy`)** subscription quotas inside **T3 Code's native `Usage → Limits`** page — with **zero T3 source patches**, **zero OAuth token extraction**, and an optional T3 theme that restores the original `#8c7bd1` pooled progress-bar look (light & dark).

![Light Mode Preview](docs/preview-light.png)
![Dark Mode Preview](docs/preview-dark.png)

<details>
<summary>iOS / stock T3 preview (same URL, no theme required)</summary>

<p>
  <img src="docs/preview-ios.png" width="380" alt="iOS / Stock T3 Preview" />
</p>

</details>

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
2. **Optional T3 Theme (`themes/t3-default-antigravity.json`)** — Works directly on the **exact same default `http://127.0.0.1:18766/usage` endpoint** with zero extra flags. Without the theme (e.g., on T3 iOS mobile or stock desktop), the bridge renders minimalist native-style labels (`5-hour` / `Weekly` or `5小时` / `每周`) prefixed with a single zero-width Unicode Variation Selector (`U+E0100..U+E01DB`, exact `0px` on iOS/stock). When you import this single universal theme, **fluid Variable `COLRv0` + `CPAL` + `GSUB` WOFF fonts** (`scripts/build-themes.mjs`, separate Light/Dark `@font-face` rules + `<480px` compact fallbacks, `~37 KB` total CSS) upgrade the exact same response into T3's `#8c7bd1` purple progress bars (135° spent-share hatching, 6px pace cutout + 2px vertical tick, seamless continuous width from `480px` to `1546px+`, Light/Dark support) **without overriding any letter or digit glyph** — every character 100% inherits whatever UI font you configure in T3 Code.
3. **Bonus `agyu.py`** — A pretty terminal box viewer for quick checks from any shell.

> **Policy note:** Section 6 of the [Antigravity Additional Terms](https://antigravity.google/terms) permits invoking the unmodified `agy` CLI in headless mode (and Google Antigravity DevRel explicitly confirmed `agy -p "/usage" --output-format json` in [pingdotgg/t3code#43955](https://github.com/pingdotgg/t3code/issues/43955)), while direct OAuth token extraction against `cloudcode-pa` remains prohibited. This project is an unofficial, opt-in local utility with on-demand caching and zero idle polling until T3 Code ships built-in support.

---

## Quick Start (3 Steps)

Requires **Python 3.10+** (standard library only) and standalone **`agy` CLI `>= 1.1.11`**. *(Node.js is only needed if you want to rebuild the theme fonts from source.)*

### 1. Sign in to the standalone `agy` CLI (`>= 1.1.11`)

Make sure **`agy` CLI `>= 1.1.11`** is installed and signed in under the **same OS user & machine where your target T3 Code server runs** (older `agy` versions treated `-p /usage` as a regular prompt). It uses your normal `~/.gemini/antigravity-cli` sign-in, separate from T3's isolated ACP profile:

```bash
# macOS / Linux
agy --print /usage --output-format json --log-file /dev/null

# Windows PowerShell
agy --print /usage --output-format json --log-file NUL
```

Verify the JSON contains `command.data.groups` with `remaining_fraction` buckets and `usage.total_tokens: 0`. If prompted to sign in, run `agy` interactively once and complete OAuth sign-in.

> **Multi-account note:** `--instance-id` only controls which T3 provider instance the HTTP source attaches to in UI; the quota numbers always come from whichever Google account is signed into the standalone `agy` CLI on that server.

### 2. Start the local HTTP bridge

Run the bridge on the **same host/environment as the T3 Code server** that will fetch the HTTP source (for remote/linked T3 environments, run it on that remote machine where `127.0.0.1:18766` resolves):

```bash
# macOS / Linux (POSIX background daemon; warms cache once on startup)
python3 agy-usage-http.py start              # English labels (default)
python3 agy-usage-http.py start --lang zh    # Chinese labels (5小时 / 每周)

# Windows PowerShell (run in foreground; keep terminal open, Ctrl+C to stop)
python agy-usage-http.py serve --warm
```

Verify it returns `HTTP 200` with `"version": 1` JSON *(if the first cold call returns `503 warming_up`, wait ~5s for `agy` to finish and retry)*:

```bash
# macOS / Linux
curl -i http://127.0.0.1:18766/usage

# Windows PowerShell
curl.exe -i http://127.0.0.1:18766/usage
```

Manage the background process on macOS / Linux anytime:

```bash
python3 agy-usage-http.py status
python3 agy-usage-http.py restart            # pass full flags if changing options (see below)
python3 agy-usage-http.py stop
```

### 3. Add it in T3 Code

1. Open **Settings → Providers → Usage providers → Add HTTP source** (`设置 → 提供商 → 用量数据提供方 → 添加 HTTP 来源`).
2. Fill in and **Save**:
   - **URL**: `http://127.0.0.1:18766/usage`
   - **Bearer Token**: *(leave blank unless you set `AGY_USAGE_TOKEN`)*
   - **Label**: `Antigravity`
3. Open **Usage → Limits** (`Cmd/Ctrl + U`) — you should immediately see grouped minimalist rows (`5-hour` / `Weekly` or `5小时` / `每周`, as in the iOS/stock preview above). Seeing clean text labels without bars means the bridge is working.
4. *(Optional desktop/web purple bars)* Open **Settings → Appearance → Add theme → Theme file** (`设置 → 外观 → 添加主题`), import [`themes/t3-default-antigravity.json`](themes/t3-default-antigravity.json), and select **`T3 Default · Antigravity`**.
   - Works on the **exact same default `http://127.0.0.1:18766/usage` URL** (no `--style theme` flag needed).
   - Desktop/Web automatically upgrades to the `#8c7bd1` fluid purple progress bars (Light & Dark, 100% inheriting your configured T3 UI font), while iOS keeps clean minimalist labels.
   - To revert anytime, switch back to the built-in **`T3 Code`** theme in **Settings → Appearance**.

### Optional: native-look theme

Prefer Antigravity to look like T3's own Codex and Claude cards (large percentage, pace icon, grey bar, reset label on the bar)?

![Native-look theme below T3's Claude cards](docs/preview-native-dark.png)

1. Change the HTTP source URL to `http://127.0.0.1:18766/usage?style=native`.
2. Import [`themes/t3-native-antigravity.json`](themes/t3-native-antigravity.json) instead of the purple theme.

For a blue, violet, and green fill based on the Antigravity icon, import
[`themes/t3-native-antigravity-gradient.json`](themes/t3-native-antigravity-gradient.json).
It uses the same `?style=native` endpoint and supports light and dark mode.
The gradient uses COLRv1 and requires desktop or a compatible Chromium browser.

Limits of this theme:

- It needs T3 in English and a card at least 560px wide.
- The bar fills in 10% steps.
- `resets now` and `Resets momentarily` are not drawn correctly.
- Like any HTTP source, the bar has no hover card or click action.
- Its reset-label font blanks the letters `e f i l n r s t`, in the reset text only.

Use the default URL on iOS or with any other theme.

---

## Options

| Flag / Env Var | Default | Description |
| --- | --- | --- |
| `--host` | `127.0.0.1` | Bind address (non-default host/port uses separate PID/cache/log files) |
| `--port` / `AGY_USAGE_HTTP_PORT` | `18766` | HTTP port |
| `--ttl` / `AGY_USAGE_TTL_SECS` | `300` | Minimum cooldown between `agy` refreshes in seconds (minimum `30`) |
| `--max-stale` / `AGY_USAGE_MAX_STALE_SECS` | `1800` | Max age in seconds to serve a cached snapshot when refreshes fail before returning `503` (must be `>= --ttl`) |
| `--warm` | `false` (`serve`) / on (`start`) | Kick off one background cache warm-up on startup |
| `--instance-id` / `AGY_PROVIDER_INSTANCE_ID` | `antigravity` | T3 `providerInstanceId` to attach the card to (matches your provider instance ID in T3; does not switch `agy` login) |
| `--lang` / `AGY_USAGE_LANG` | `en` | Window labels (`en` or `zh`; changes only window labels, not T3's UI locale; overridable via `?lang=`) |
| `--style` / `AGY_USAGE_STYLE` | `plain` | Display style: `plain` (**recommended default** — minimalist on iOS/stock + full fluid purple bars with the desktop theme), `bars` (`■■■■■■■■■□`), `dots` (`●●●●●●●●●○`), `lines` (`━━━━━━━━━─`), `theme` (optional legacy single-card layout, **not** required for the theme), or `native` (only for the [native-look theme](#optional-native-look-theme)); overridable via `?style=` |
| `--plain` | `false` | Alias for `--style plain` |
| `--agy-bin` | `agy` | Custom path to the `agy` binary |
| `AGY_USAGE_TOKEN` | *(empty)* | Optional Bearer token required on `/usage` `Authorization` header |

### Common Recipes

```bash
# Try a different language or bar style live without restarting (shares the same cache)
curl -i "http://127.0.0.1:18766/usage?lang=zh&style=bars"

# Persist new options on a running macOS/Linux daemon
# (Note: running `start` while already running prints "Already running" and keeps old flags;
#  use `restart` with all custom flags you want kept.)
python3 agy-usage-http.py restart --lang zh --ttl 300

# After switching your standalone `agy` Google account, force one immediate refresh
# (do NOT save `?refresh=1` in your T3 Code source URL)
curl -i "http://127.0.0.1:18766/usage?refresh=1"
```

---

## Troubleshooting & Uninstall

### Quick diagnostics

```bash
# Check daemon health, cache age, active style/lang, and last error code
curl -i http://127.0.0.1:18766/health

# Test the underlying CLI independently
python3 agyu.py
```

- **`503 warming_up`**: Normal on the very first cold request — `/usage` waits up to 8s synchronously while `agy` finishes (up to 60s timeout). Retry a few seconds later.
- **`401 unauthorized`**: `AGY_USAGE_TOKEN` is set on the bridge, so add the matching **Bearer Token** in T3's HTTP source settings.
- **`cli_not_found`**: `agy` is not on the daemon's `PATH`. Restart with `--agy-bin /full/path/to/agy`.
- **Logs & cache files**: stored at `~/.cache/agy-usage-http.log`, `~/.cache/agy-usage-http.json`, and `~/.cache/agy-usage-http.pid` (or `~/.cache/agy-usage-http-<host>-<port>.*` for custom host/port).

### Uninstall

1. Stop the bridge: `python3 agy-usage-http.py stop` on macOS/Linux (or `Ctrl+C` in the Windows terminal).
2. Remove the HTTP source in T3 Code (**Settings → Providers → Usage providers**).
3. *(If you imported the theme)* Switch back to **`T3 Code`** in **Settings → Appearance** and delete `T3 Default · Antigravity`.
4. Optionally remove cached files: `rm -f ~/.cache/agy-usage-http*`.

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

The purple theme embeds **4 small bar-only WOFF fonts** — Light & Dark fluid **Variable `COLRv0` + `CPAL` + `GSUB`** desktop fonts (`~6 KB` each, driven by CSS `font-variation-settings: "BARW" tan(atan2(100cqi - 146px, 1px))` for seamless width adaptation across `480px..1546px+`) and Light & Dark compact fallbacks (`~4.8 KB` each for `<480px`), totaling **`~37 KB` CSS / `~43 KB` JSON** (well within T3's 100K-char CSS limit and 256 KiB import limit; Light/Dark are baked into separate `@font-face` rules because T3 strips `@font-palette-values`). Every byte is reproducibly generated from source with zero dependencies and zero third-party font files:

```bash
node scripts/build-themes.mjs
```

The native-look theme also embeds three icon fonts from `scripts/native-icons.json`. Rebuild them only if you change the icons (this step needs `fonttools`):

```bash
uv run --no-project --with fonttools python scripts/build-native-icons.py
```

After rebuilding the native-look theme, regenerate its gradient variant with:

```bash
uv run --no-project --with fonttools==4.61.1 python scripts/build-gradient-theme.py
```

### Caveat on Theme CSS

Because T3 Code's public `Usage → Limits` HTTP card DOM does not currently expose a source-ID attribute, the theme CSS matches HTTP quota cards whose first account group has 2+ windows (`section.space-y-3.rounded-xl.border.p-4`). By design, the embedded fonts only map invisible state codepoints (`U+E0100..U+E01DB`) and bar characters (`■`/`□`, `●`/`○`, `━`/`─`, `█`/`░`, etc.), never overriding any letter or digit glyph, so all text and numbers always match your configured T3 UI font. If a future T3 Code update changes those classes — or adds native pooled bars for `kind: "http"` sources — simply switch back to the stock T3 theme and keep running `agy-usage-http.py` as-is.

## License

MIT
