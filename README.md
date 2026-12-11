# Market Alert Bot

![CI](https://github.com/Ramdo7/market-alert-bot/actions/workflows/ci.yml/badge.svg)

A small, low-maintenance service that watches breaking financial news and Donald Trump's
Truth Social posts, uses an LLM (Claude Haiku) to decide which items are genuinely
market-moving, and pushes a short Spanish summary to Telegram with the assets affected and
the likely direction of the move.

It only informs. It never trades.

```
🇺🇸 Trump anuncia aranceles del 50 % a todos los semiconductores importados

La medida entra en vigor de inmediato y encarece los chips fabricados fuera de EE. UU.;
golpea a fabricantes como Nvidia y al sentimiento tecnológico.

Activos:
• Nvidia: 🔴 ▼ baja (confianza alta)
• Nasdaq 100: 🔴 ▼ baja (confianza media)
• MSCI Emergentes: 🔴 ▼ baja (confianza media)

Impacto 9/10 · Trump en Truth Social · hace 3 min
Fuente original
```
*(Illustrative example, not a real event.)*

## Features

- **Signal over noise.** A three-stage funnel (dedup → keyword pre-filter → LLM scoring)
  sends only items scoring ≥ 8/10 (≥ 7 for Trump posts), with a daily cap.
- **Structured LLM output.** The model is forced to answer through a JSON-schema tool call
  (score, event key, affected assets, direction, confidence, Spanish summary), validated with
  Pydantic. Malformed entries are dropped, not crashed on.
- **Event-level deduplication.** Exact duplicates are caught in SQLite by URL, normalised
  title and cross-source post ID; *the same event reported by different outlets* is caught by
  giving the LLM the last 24 h of alerts and asking for an `event_key` / `duplicate_of`.
- **Cost guard.** Token usage is recorded per day and LLM calls stop once a configurable
  daily budget is reached.
- **Self-monitoring.** Telegram warnings when a source fails for an hour and when it
  recovers, plus a daily "still alive" summary with volume and estimated cost.
- **Runs unattended.** Docker image with a health check, automatic restarts, a persistent
  volume and log rotation; CI runs lint, tests and an image build on every push.
- **Prompt-injection aware.** Scraped text is escaped, wrapped in tagged blocks and declared
  untrusted in the system prompt.
- **Tracked assets:** S&P 500, Nasdaq 100, MSCI Emerging Markets, Nvidia, Anthropic (ANT),
  crude oil, Bitcoin.

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        TS[Truth Social API<br/>curl_cffi]
        TT[trumpstruth.org RSS<br/>fallback mirror]
        GN[Google News<br/>search feeds]
        OF[Fed / Nvidia<br/>newsrooms]
        RSS[MarketWatch, CNBC,<br/>CoinDesk, Cointelegraph]
    end
    Sources --> C[Collectors<br/>parallel fetch]
    C --> A[Age filter<br/>≤ 3 h]
    A --> D[(SQLite<br/>seen keys)]
    D --> P[Keyword<br/>pre-filter]
    P --> L[Claude Haiku<br/>batched tool call]
    R[(Recent alerts<br/>24 h)] --> L
    L --> X[Policy: threshold,<br/>duplicates, daily cap,<br/>quiet hours]
    X --> T[Telegram]
    X --> R
```

Every 5 minutes the bot runs one cycle:

1. **Collect** all sources in parallel. A failing source is logged and skipped.
2. **Drop** items older than `MAX_ITEM_AGE_MINUTES` and items already seen. An item is
   remembered under several keys (canonical URL, normalised title, Truth Social post ID),
   so the same story from two feeds is processed once.
3. **Pre-filter** news with a permissive keyword regex and a noise list (personal-finance
   columns, opinion, explainers). Trump posts and official sources always go to the LLM.
4. **Score** the candidates with Claude Haiku in batches of up to 15. The prompt contains
   a scoring rubric, the list of tracked assets and the headlines alerted in the last 24 h.
5. **Decide**: apply thresholds, drop duplicates of recent events, enforce the daily cap
   (only 10/10 events get past it) and send silently during quiet hours.
6. **Housekeeping**: daily heartbeat, purge of dedup keys older than 7 days.

On the very first run the bot only *remembers* the current backlog, so it does not open with
a burst of hours-old news.

## Cost

Estimated running costs as of December 2026:

| Item | Monthly |
|---|---|
| Claude Haiku 5.5 ($0.10 / $0.50 per million input / output tokens) | ≈ $1–2 |
| Small VPS (e.g. OVHcloud VPS-1, 1 vCPU is plenty) | ≈ €5 incl. VAT |
| Telegram Bot API, RSS feeds | free |
| **Total** | **≈ €7** |

How the LLM estimate is built: ~250 candidate items/day reach the model after deduplication
and pre-filtering, in ~120 calls of ~1.3k fixed tokens (prompt + tool schema) plus ~150
tokens per item, with short outputs for low-scoring items. That comes to roughly 300k input
and 25k output tokens per day. The worst case is capped by `DAILY_LLM_BUDGET_USD`
(default $0.30/day, about $9/month).

## Quick start (local)

Requirements: Python 3.11+, an [Anthropic API key](https://console.anthropic.com/) and a
Telegram bot.

```bash
git clone https://github.com/Ramdo7/market-alert-bot.git
cd market-alert-bot
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env          # then fill in ANTHROPIC_API_KEY
```

**1. Check the sources** (no keys needed):

```bash
python -m marketbot check-sources
```

**2. Try it without Telegram.** This analyses the current news and prints the alerts it
would send:

```bash
python -m marketbot once --dry-run --no-warmup
```

Set `LOG_LEVEL=DEBUG` to see the score and reasoning for every item.

**3. Connect Telegram.**

1. Talk to [@BotFather](https://t.me/BotFather), run `/newbot`, and copy the token into
   `TELEGRAM_BOT_TOKEN`.
2. Open your new bot in Telegram and send it `/start`.
3. Run `python -m marketbot telegram-chat-id` and copy the value into `TELEGRAM_CHAT_ID`.
4. Run `python -m marketbot test-telegram`.

**4. Run it for real:**

```bash
python -m marketbot run
```

## Deployment (Docker)

The bot ships as a small Docker image (Python 3.12 slim, non-root user, health check) with
a Compose file that adds automatic restarts, a persistent volume for the SQLite database
and log rotation.

```bash
docker compose up -d --build      # build and start in the background
docker compose ps                 # should show "healthy"
docker compose logs -f            # follow the logs
```

`.env` is passed in at runtime and never copied into the image. `config/` is mounted
read-only, so sources can be edited without a rebuild.

For a step-by-step guide from a fresh Ubuntu VPS (SSH keys, firewall, Docker, updates), see
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Commands

| Command | What it does |
|---|---|
| `run [--dry-run]` | Poll forever (production mode). Stops cleanly on SIGINT/SIGTERM. |
| `once [--dry-run] [--no-warmup]` | Run a single cycle. |
| `check-sources` | Fetch every source once and report item counts and freshness. |
| `test-telegram` | Send a test message. |
| `telegram-chat-id` | Print the chat ID of whoever messaged the bot. |
| `healthcheck` | Exit 0 if the loop finished a cycle recently (used by Docker). |

`--dry-run` prints alerts instead of sending them and uses a separate database
(`data/marketbot.dry-run.db`), so experiments never affect the real bot's memory.

## Configuration

Everything is configured through environment variables (or `.env`). See
[`.env.example`](.env.example) for the full list. The most useful ones:

| Variable | Default | Meaning |
|---|---|---|
| `MIN_IMPACT_SCORE` | 8 | Minimum LLM score (0–10) to alert on news |
| `TRUMP_MIN_IMPACT_SCORE` | 7 | Same, for Trump posts |
| `MAX_ALERTS_PER_DAY` | 8 | Beyond this, only 10/10 events are sent |
| `QUIET_HOURS` | *(empty)* | e.g. `23-07`: alerts still arrive, but silently |
| `DAILY_LLM_BUDGET_USD` | 0.30 | Stop calling the LLM for the rest of the day after this |
| `ANTHROPIC_MODEL` | `claude-haiku-5-5` | Any Claude model ID |
| `POLL_INTERVAL_SECONDS` | 300 | Time between cycles |

Sources live in [`config/sources.yaml`](config/sources.yaml). Three source types are
supported: `rss`, `google_news` (a search query) and `truthsocial` (an account handle).

To track another asset, add it to `Asset`, `ASSET_DESCRIPTIONS` and `ASSET_LABELS_ES` in
`src/marketbot/models.py`. The prompt and tool schema are generated from those.

## Project layout

```
src/marketbot/
├── __main__.py        CLI and polling loop
├── config.py          Settings (pydantic-settings) and sources.yaml loader
├── models.py          NewsItem, Assessment, tracked assets, dedup keys
├── collectors/        RSS / Google News / Truth Social fetchers
├── prefilter.py       Cheap keyword filter before the LLM
├── classifier.py      Prompt, tool schema and Anthropic client
├── pipeline.py        One cycle: collect → dedup → filter → score → alert
├── storage.py         SQLite: seen keys, alerts, daily stats, key/value
├── notifier.py        Telegram client and message formatting
└── health.py          Liveness marker for the Docker health check
tests/                 pytest suite with a fake LLM, fake notifier and feed fixtures
docs/DEPLOYMENT.md     VPS deployment guide
Dockerfile, docker-compose.yml
.github/workflows/     CI: lint, tests and Docker build on every push
```

## Testing

```bash
pytest          # 34 tests, no network or API key needed
ruff check .    # lint
```

The LLM is hidden behind a small `Classifier` protocol, so the whole pipeline is tested with
a deterministic fake. That covers warm-up, cross-outlet duplicates, thresholds, the daily
cap, the budget guard, quiet hours, retries after API errors, source failure alerts and
the heartbeat.

## Design decisions

- **Polling plus RSS, not a paid news API.** Free feeds and Google News search feeds carry
  wire-service headlines within minutes, which is enough for a 5-minute alert target and
  costs nothing.
- **One batched, forced tool call per cycle.** Batching cuts the fixed prompt cost per item.
  Forcing the tool call gives machine-readable output without fragile text parsing.
- **Deduplication split between code and LLM.** Exact duplicates are cheap to catch in
  SQLite. "Same event, different words" is a semantic problem, so it goes to the model,
  which sees the last 24 h of alert headlines.
- **Fail soft.** A broken source, a malformed model answer or a Telegram hiccup never stops
  the loop. Unassessed items are retried on the next cycle, and persistent problems are
  reported on Telegram.
- **Truth Social with a fallback.** There is no official API. The bot reads the public
  Mastodon-compatible endpoint through `curl_cffi`, which is needed to get past Cloudflare,
  and also reads an independent RSS mirror. Both share the original post ID, so posts
  are never alerted twice.

## Limitations

- RSS and scraping endpoints change. `check-sources` and the failure alerts exist to make
  this visible, but expect to edit `sources.yaml` occasionally.
- Direction calls are the model's judgement of the most likely immediate reaction, not a
  prediction of price.
- Not financial advice.

## Roadmap

- [x] Local MVP with tests
- [x] Docker image and `docker compose` deployment
- [x] Deployment guide for a small VPS
- [x] GitHub Actions CI (lint, tests, Docker build)
- [ ] Weekly digest of the most important events
- [ ] Track which alerts were followed by a real price move, to tune the threshold

## License

MIT
