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
   - **Zero idle polling**: only runs `agy` on demand when T3 requests `/usage` and the cache is older than `--ttl` (default **300s / 5 min**).
   - **Stale-while-revalidate**: serves the cached snapshot in `<2ms` and refreshes asynchronously in the background so T3 never hits HTTP timeouts.
2. **Optional T3 Theme (`themes/t3-default-antigravity-{en,zh}.json`)** — Because T3's HTTP quota source currently renders plain text rows, the theme embeds reproducible **OpenType `COLRv0/CPAL + GSUB` WOFF fonts** (`scripts/build-themes.mjs`) that fuse all 10 emoji meter squares (`🟩`/`🟨`/`🟥`/`⬜` + inline pace-slot marker `⬛`/`🟦`/`🟪`/`🟫`, all `Emoji_Presentation=Yes` in one HarfBuzz run across macOS, Windows, and Linux) into a single atomic COLRv0 progress bar matching T3's original Antigravity `#8c7bd1` look (135° spent-share hatching, vertical remaining-time pace marker, pixel-aligned `94px` cards across 4 responsive breakpoints `Med`/`Mid`/`Wide`/`XL`, and Light/Dark support).
3. **Bonus `agyu.py`** — A pretty terminal box viewer for quick checks from any shell.

> **Important note on Google's policy:** As noted in [pingdotgg/t3code#43343](https://github.com/pingdotgg/t3code/discussions/43343), Google forum replies state that wrapping `agy -p` inside third-party apps is not officially supported on consumer plans, which is why T3 cannot ship built-in polling. This project is strictly an opt-in, local-only, user-run utility with on-demand caching and zero idle polling — use it at your own discretion.

---

## Quick Start (3 Steps)

### 1. Sign in to the standalone `agy` CLI once

Make sure `agy` works in your terminal (it uses your normal `~/.gemini/antigravity-cli` sign-in, separate from T3's isolated ACP profile):

```bash
agy --print /usage --output-format json --log-file /dev/null
```

If prompted to sign in, run `agy` interactively once and complete OAuth sign-in.

### 2. Start the local HTTP bridge

```bash
# English labels (default)
python3 agy-usage-http.py start

# Or Chinese labels (5小时 / 每周)
python3 agy-usage-http.py start --lang zh
```

Verify it responds with `version: 1` JSON:

```bash
curl -s http://127.0.0.1:18766/usage
```

Manage the background process anytime:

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
3. *(Optional)* To get the pooled `#8c7bd1` progress-bar UI shown in the screenshots above, import either:
   - [`themes/t3-default-antigravity-en.json`](themes/t3-default-antigravity-en.json) (English UI)
   - [`themes/t3-default-antigravity-zh.json`](themes/t3-default-antigravity-zh.json) (Chinese UI)

   > Even **without** importing the custom theme, the HTTP source works out of the box and shows colored square progress bars (`🟩🟩🟩🟩🟩🟩🟩🟩🟩⬜`) inside T3's default card. Pass `--plain` if you prefer plain text labels without emoji blocks.

---

## Options

| Flag / Env Var | Default | Description |
| --- | --- | --- |
| `--port` / `AGY_USAGE_HTTP_PORT` | `18766` | Local loopback port (`127.0.0.1` only) |
| `--ttl` / `AGY_USAGE_TTL_SECS` | `300` | Minimum cooldown between `agy` refreshes (seconds) |
| `--instance-id` / `AGY_PROVIDER_INSTANCE_ID` | `antigravity` | T3 `providerInstanceId` to bind the quota to |
| `--lang` / `AGY_USAGE_LANG` | `en` | Window labels: `en` or `zh` |
| `--plain` | `false` | Emit plain labels (`5-Hour`, `Weekly`) with no Unicode meter blocks |
| `--agy-bin` | `agy` | Custom path to the `agy` binary |
| `AGY_USAGE_TOKEN` | *(empty)* | Optional Bearer token required on `Authorization` header |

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

The custom themes embed small (`~1.9 KB` each) COLRv0/CPAL + GSUB WOFF fonts so you don't need external font hosts. Every byte is reproducibly generated from source with zero npm dependencies:

```bash
node scripts/build-themes.mjs
```

### Caveat on Theme CSS

The theme CSS targets the current T3 Code `Usage → Limits` HTTP card DOM classes (`section.space-y-3.rounded-xl.border.p-4`). If a future T3 Code update changes those classes — or adds native pooled bars for `kind: "http"` sources — simply switch back to the stock T3 theme and keep running `agy-usage-http.py` as-is.

## License

MIT
