# Trap Verdict

A free Solana memecoin trap checker. Paste a contract address and get a **SAFE**, **CAUTION**, or **TRAP** verdict in seconds.

**Try it free:** [https://t.me/TrapVerdictBot](https://t.me/TrapVerdictBot)

X: [x.com/nightshiftbotai](https://x.com/nightshiftbotai)

This repo is the scanner and Telegram bot that powers @TrapVerdictBot. It uses public DexScreener and Solana RPC endpoints — no paid API keys required.

## What it checks

- **Mint authority** — still active means supply can be inflated
- **Freeze authority** — still active means wallets can be frozen
- **Liquidity** — fake-liquidity signature (`liq > mcap`), dead LP (under $1,000), or thin LP (under $5,000)
- **Holder concentration** — top non-LP holder and top-10 share (pool accounts excluded)
- **Honeypot-style flow** — many buys and zero sells over 24h
- **Issuer / bridged tokens** — known bridge or issuer authorities are downgraded (not treated as a typical memecoin rug)

## How verdicts work

- **TRAP** — one or more red flags: active mint or freeze authority (on a typical memecoin), `liq > mcap`, dead LP, or extreme concentration (one non-LP wallet holds 50%+).
- **CAUTION** — yellow flags only: thin LP, high concentration (top holder 20%+ or top 10 hold 60%+), no pair or mint data, buy/sell oddities, or an issuer/bridged token whose only flags are mint/freeze.
- **SAFE** — no obvious structural traps (mint and freeze renounced, liquidity below market cap, no extreme concentration). **SAFE never means safe.** Every memecoin is high risk.

Hold Watch (optional, `/watch` in the bot) alerts if LP drains 25% or falls under $1,000, market cap dumps 35%, or a fake-liquidity flip appears.

## Quickstart

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# set TELEGRAM_BOT_TOKEN in .env (from @BotFather)
set -a && source .env && set +a
python3 bot.py
```

Scan a contract from the CLI (no Telegram token needed):

```bash
python3 scanner.py <SOLANA_CA>
```

Run the unit tests:

```bash
python3 test_scanner.py
```

`test_live_scan` hits public RPC and DexScreener. Everything else is offline.

### Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Yes, for the bot | Telegram bot token from @BotFather |
| `TELEGRAM_ADMIN_ID` | No | If set, only this Telegram user id can run `/stats` |
| `TRAP_DB` | No | SQLite path (default: `data/trap_verdict.db`) |

## Not financial advice

Trap Verdict flags structural traps. It does not predict price, detect every scam, or tell you to buy or sell. A clean scan rules out some traps, not a bad bet. You can still lose everything.

## License

MIT. Copyright Night Shift.
