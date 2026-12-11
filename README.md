# XAU/USD Basket Scalper Bot

Automated "basket scalping" on gold (XAU/USD) via **Python + MetaTrader 5**,
built for an **Exness** account.

> ⚠️ **Trading risk.** This bot places real orders when `DRY_RUN = False`. It can
> lose money. Use a **demo account** until you fully trust it. You run it on your
> own machine, under your own account — you are responsible for every trade.

## How the strategy works

1. A **trend filter** (price vs a moving average) picks the direction: above MA →
   BUY only, below → SELL only.
2. The bot opens a 0.01-lot trade, then **grids**: each time price moves
   `GRID_STEP` dollars against the basket, it adds another 0.01 trade (up to
   `MAX_TRADES`), averaging the entry.
3. When the **combined floating profit of all open trades ≥ `PROFIT_TARGET`
   ($1)**, it **closes the whole basket**.
4. If combined P&L falls to **`BASKET_STOP`**, it closes everything to cap the loss.

All settings live in [`config.py`](config.py).

## Files

| File | Purpose |
|---|---|
| `config.py` | All tunable settings (safety switches, lot, grid, targets). |
| `check_connection.py` | Read-only test — proves it can see your account & gold. Places no trades. |
| `mt5_client.py` | Wrapper around the MetaTrader5 API (connect, prices, orders). |
| `bot.py` | The main trading loop. |
| `docs/DEVLOG.md` | Step-by-step development log. |

## Setup

```bash
pip install -r requirements.txt
```

The **MetaTrader 5 terminal must be open and logged into your account** while the
bot runs (the Python package talks to that running terminal).

## Running

1. **Connection test** (safe, read-only):
   ```bash
   python check_connection.py
   ```
2. **Dry run** (bot thinks & logs, sends NO orders — `DRY_RUN = True` in config):
   ```bash
   python bot.py
   ```
3. **Live-on-demo** (real orders on the DEMO account): set `DRY_RUN = False`,
   keep `ALLOW_LIVE_ACCOUNT = False`, run `python bot.py`.

## Stopping

- Press **Ctrl-C** (leaves open positions as they are), or
- Create a file named **`STOP`** in this folder — the bot closes the basket and
  exits on its next loop.

## Going live (real money)

Only after thorough demo testing. Set `ALLOW_LIVE_ACCOUNT = True` and log the
terminal into your real account. Start with the smallest lot and a tight
`BASKET_STOP`.


<!-- asd -->