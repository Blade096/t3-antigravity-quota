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
2. **Optional T3 Theme (`themes/t3-default-antigravity.json`)** — Because T3's HTTP quota source currently renders plain text rows, this single universal theme embeds reproducible **OpenType `COLRv0/CPAL + GSUB` WOFF fonts** (`scripts/build-themes.mjs`) that fuse all 10 emoji meter squares (`🟩`/`🟨`/`🟥`/`⬜` + inline pace-slot marker `⬛`/`🟦`/`🟪`/`🟫`, all `Emoji_Presentation=Yes` in one HarfBuzz run across macOS, Windows, and Linux) into a single atomic COLRv0 progress bar matching T3's original Antigravity `#8c7bd1` look (135° spent-share hatching, 6px pace cutout + 2px vertical tick, pixel-aligned `94px` cards across 4 responsive breakpoints `Med`/`Mid`/`Wide`/`XL`, Light/Dark support, and automatic `:lang(...)` suffix localization across all 10 T3 UI languages), plus a tiny `~2.5 KB` monochrome GSUB font (`T3 Antigravity Pill`) that rewrites EN/ZH right-hand pills to show only `↻ 3h 25m` / `↻ 4小时24分钟` and collapses unused `100%` pills to `0px` (hidden).
3. **Bonus `agyu.py`** — A pretty terminal box viewer for quick checks from any shell.

> **Important note on Google's policy:** As noted in [pingdotgg/t3code#43343](https://github.com/pingdotgg/t3code/discussions/43343), Google forum replies state that wrapping `agy -p` inside third-party apps is not officially supported on consumer plans, which is why T3 cannot ship built-in polling. This project is strictly an opt-in, local-only, user-run utility with on-demand caching and zero idle polling — use it at your own discretion.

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
   - **URL**: `http://127.0.0.1:18766/usage` *(clean grouped `█████████░` monochrome bars out of the box on T3's stock theme — or `http://127.0.0.1:18766/usage?style=theme` if you import the custom pooled-bar theme below)*
   - **Bearer Token**: *(leave blank unless you set `AGY_USAGE_TOKEN`)*
   - **Label**: `Antigravity`
3. *(Optional)* To get the native `#8c7bd1` pooled progress-bar UI shown in the screenshots above, import [`themes/t3-default-antigravity.json`](themes/t3-default-antigravity.json) and point the source URL to `http://127.0.0.1:18766/usage?style=theme` (or start the bridge with `--style theme`). The theme automatically follows T3 Code's UI language (`left` / `剩余` / `剩餘` / `残り` / `남음` / `übrig` / `restante` / `restant` / `осталось` / `kvar`) via `:lang(...)` and supports both Light and Dark modes.

   > You can switch display styles live via query parameter (`?style=bars`, `?style=lines`, `?style=plain`, `?style=theme`) or `?lang=en|zh` without restarting the bridge — all styles share the same cached snapshot.

---

## Options

| Flag / Env Var | Default | Description |
| --- | --- | --- |
| `--port` / `AGY_USAGE_HTTP_PORT` | `18766` | HTTP port (binds `127.0.0.1` by default; non-default host/port uses separate PID/cache files) |
| `--ttl` / `AGY_USAGE_TTL_SECS` | `300` | Minimum cooldown between `agy` refreshes (seconds) |
| `--max-stale` / `AGY_USAGE_MAX_STALE_SECS` | `1800` | Max age (seconds) to keep serving a cached snapshot when refreshes fail before returning `503` |
| `--instance-id` / `AGY_PROVIDER_INSTANCE_ID` | `antigravity` | T3 `providerInstanceId` to attach the card to (does not switch `agy` login) |
| `--lang` / `AGY_USAGE_LANG` | `en` | Window labels: `en` or `zh` (also overridable per-request via `?lang=`) |
| `--style` / `AGY_USAGE_STYLE` | `bars` | Display style: `bars` (`█████████░`, stock theme default), `lines` (`━━━━━━━━━─`), `plain`, or `theme` (for `themes/t3-default-antigravity.json`; overridable per-request via `?style=`) |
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

The theme embeds 10 small COLRv0/CPAL + GSUB bar WOFF fonts (`~4.7–5.1 KB` each) plus 1 monochrome GSUB pill WOFF font (`~2.5 KB`; `~84 KB` total CSS / `~90 KB` JSON, well within T3's 100K-char CSS limit and 256 KiB import limit) so you don't need external font hosts. Every byte is reproducibly generated from source with zero npm dependencies:

```bash
node scripts/build-themes.mjs
```

### Caveat on Theme CSS

Because T3 Code's public `Usage → Limits` HTTP card DOM does not currently expose a source-ID attribute, the theme CSS matches the flat single-account HTTP card structure (`section.space-y-3.rounded-xl.border.p-4` with 1 account and 2+ windows — cleanly supporting 4-window, 5-window `Gemini 4 Argon`, or any future Antigravity window count). In English and Chinese UI locales (`en`, `zh`), the embedded `T3 Antigravity Pill` GSUB font rewrites the right-hand pill (`82% left · resets in 3h 25m` → `↻ 3h 25m`, `剩余 97% · 4 小时 24 分钟 后重置` → `↻ 4小时24分钟`) and collapses unused `100% left` / `剩余 100%` rows to `0px` so no pill appears; other locales gracefully fall back to the full pill text. If a future T3 Code update changes those classes — or adds native pooled bars for `kind: "http"` sources — simply switch back to the stock T3 theme and keep running `agy-usage-http.py` as-is.

## License

MIT
