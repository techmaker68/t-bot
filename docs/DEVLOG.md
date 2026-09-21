# Development Log — XAU/USD Basket Scalper Bot

This log records **every step** of building the bot, in order, so the whole
project can be understood and rebuilt from scratch. Newest entries at the bottom.

---

## Step 0 — Goal & Strategy (agreed with owner)

**What the bot does:**
Automated "basket scalping" on **XAU/USD** (gold) through an **Exness** account,
driven from **Python** talking to the **MetaTrader 5** terminal running locally.

**Strategy, in plain words:**
1. Open small (0.01 lot) trades in **one direction**, chosen by a **trend filter**
   (price above a moving average → buy only; below → sell only).
2. Build a **grid**: whenever price moves `GRID_STEP` against the open trades,
   add another 0.01 trade — up to `MAX_TRADES` (10). This averages the entry so a
   small reversal is enough to reach profit.
3. When the **combined floating profit of all open trades ≥ `PROFIT_TARGET`
   ($1)** → **close the entire basket immediately** (the win condition).
4. If the combined loss ever reaches **`BASKET_STOP` (e.g. −$10)** → close the
   entire basket to cap the loss (hard safety stop).
5. Repeat.

**Key money math (why the numbers work):**
- For gold, `0.01 lot = 1 ounce`, so **each $1.00 move in the gold price = $1.00
  profit per 0.01 lot**.
- 10 trades = 0.10 lot = 10 oz → a **$0.10 move in gold ≈ $1.00** combined P&L.
- **Spread warning:** XAU spread (~$0.15–0.40) is subtracted first, so the basket
  must recover the spread *before* it can reach the $1 target. This bot is only
  safe on a **raw / low-spread** Exness account.

**Safety rules baked in from day one:**
- **Demo account only** until explicitly moved to live.
- Hard basket stop-loss (caps worst case per basket).
- Max number of open trades (caps total exposure).
- A `DRY_RUN` switch that logs what it *would* do without sending orders.
- A kill-switch file / Ctrl-C clean shutdown.

---

## Step 1 — Environment check

- **Python:** 3.13.1 (`py`/`python` both work), pip 25.0.1. ✅
- **MetaTrader 5 terminal:** installed, logged into an Exness **demo** account. ✅
- **`MetaTrader5` Python package:** not installed at first → installing via
  `python -m pip install MetaTrader5`.
  - NOTE: the official package historically lagged new Python versions. If the
    3.13 install fails, fallback options are recorded in the log below.

---

## Step 2 — Project scaffold

Created standalone project at `C:\development\xau-scalper-bot\` (unrelated to any
other project). Structure:

```
xau-scalper-bot/
├─ docs/
│  └─ DEVLOG.md         # this file
├─ config.py            # all tunable settings in one place
├─ bot.py               # the main trading loop
├─ mt5_client.py        # thin wrapper around MetaTrader5 calls
├─ requirements.txt
└─ README.md
```

---

## Step 3 — Dependencies installed

- `python -m pip install MetaTrader5` → success. Installed **MetaTrader5
  5.0.6180**, imports cleanly on Python 3.13.1. ✅
- Recorded in `requirements.txt`.

## Step 4 — Code written

Four modules, each single-purpose and heavily commented:
- `config.py` — every tunable in one place, with DRY_RUN and live-account guards.
- `mt5_client.py` — connect, symbol resolution (handles Exness suffixes),
  prices, moving average, position reads, order open/close, close-all.
- `bot.py` — the main loop (kill-switch → read basket → win/stop exits →
  open-first / add-grid).
- `check_connection.py` — read-only sanity check that trades nothing.

Design decisions:
- Trades are stamped with `MAGIC = 20260920` so the bot only ever manages its
  own trades and never touches manual ones.
- Basket P&L = sum of `position.profit + position.swap`. Commission (raw
  accounts) is charged separately by the broker and not in `profit`; if using a
  commission account, nudge `PROFIT_TARGET` up to cover it.
- Filling mode is chosen from what the symbol reports as supported (FOK/IOC/
  RETURN) to avoid "unsupported filling" rejects common on Exness.

## Step 5 — Live connection verified (read-only)

Ran `python check_connection.py` against the running terminal:
- Account **#472615615**, **DEMO**, server `Exness-MT5Trial16`,
  balance **$16,236.71 USD**. ✅
- Symbol `XAUUSD` auto-resolved to **`XAUUSDm`** (suffix handling works). ✅
- Live gold: bid 4378.06 / ask 4378.32, **spread $0.26**.
- Trend filter (MA-50, M5) read **SELL**. Zero open trades, basket P&L $0.00.

**Spread reality check at these prices:** 0.01 lot = 1 oz. A $0.26 spread means
each new trade opens ~$0.26 in the red. The basket must recover that before it
can reach the +$1 target. Confirms this needs a low-spread account and that
`GRID_STEP`/`PROFIT_TARGET` should be tuned with the live spread in mind.

## Step 6 — Dry run observed

Ran `python bot.py` (DRY_RUN=True) for a ~16s window on Saturday (gold market
closed; MT5 served last Friday price). Log confirmed:
- Connect + account/symbol read correct.
- Loop fires every 2s, trend filter reads **SELL**, decides "open first trade",
  logs "DRY-RUN: would open SELL 0.01 lot" — no orders sent. ✅

**Known dry-run limitation (expected):** because no position is ever really
opened, the bot always sees 0 open trades and repeats step 1. Dry-run validates
connection + trend + loop, but cannot exercise grid-adds or the +$1 basket
close. Those require a **live-on-demo** run (real fills, demo money).

**Weekend testing note:** forex/gold is closed weekends. To test the full cycle
on a weekend, temporarily set `SYMBOL = "BTCUSD"` (crypto trades 24/7 on Exness;
the symbol resolver + XAUUSD-specific math would need revisiting for crypto
tick value — flagged for later, not changed yet).

## Step 7 — Web dashboard UI added

Owner asked for a simple UI (live logs, config/status, kill-switch button).

Refactor so UI and CLI share one brain:
- New `engine.py` — `TradingEngine` class holding the loop, a live `status`
  dict the UI polls, a `stop_event` (kill switch), and a `log_fn` callback.
- `bot.py` slimmed to a thin CLI wrapper around the engine (Ctrl-C → stop_event).
- New `dashboard.py` — Flask app (installed Flask) serving one page at
  `http://127.0.0.1:5000` (local-only). Runs the engine in a background thread.
  Shows account, config, live price/spread/trend, basket count + combined P&L,
  last action, and a scrolling colour-coded log. Buttons: START and a red
  KILL SWITCH (stops the engine and closes the basket when not in dry-run).
- `.claude/launch.json` added for one-command preview.

## Step 8 — Switched test instrument to crypto (weekend)

- Probed Exness symbols: `BTCUSDm` live (bid ~80,330, **spread ~$10**,
  min lot 0.01, contract 1 BTC/lot, tick_value 0.01).
- Because MT5 reports profit in USD, `PROFIT_TARGET`/`BASKET_STOP` are
  instrument-agnostic; only `GRID_STEP` needed rescaling → set to **$50** for BTC.
- config.py now: `SYMBOL = "BTCUSD"`, `GRID_STEP = 50.0` (gold values kept in
  comments for easy switch-back).

## Step 9 — BUG FOUND & FIXED: symbol resolver was hardcoded to gold

- First dashboard dry-run showed **XAUUSDm** despite `SYMBOL="BTCUSD"`.
- Cause: `resolve_symbol()` fell back to a **hardcoded** `startswith("XAUUSD")`
  search whenever the exact name wasn't found (Exness has no bare "BTCUSD",
  only "BTCUSDm").
- Fix: fallback now searches for `config.SYMBOL` as the prefix and picks the
  shortest match (so "BTCUSD" → "BTCUSDm", not "BTCUSDTm").
- Re-tested: dashboard now resolves **BTCUSDm** at ~$80,321, spread $10,
  trend filter live. Dry-run loop + UI confirmed working end to end. ✅

## How to run the UI

```
cd C:\development\xau-scalper-bot
python dashboard.py         # then open http://127.0.0.1:5000
```

DRY-RUN (default) = safe, no orders. To do the real crypto mechanics test on
DEMO: set `DRY_RUN = False` in config.py, restart dashboard.py, click START.
KILL SWITCH (or the STOP file) stops it and closes the basket.

## Step 10 — Trade history, stats & charts

Owner asked for a trades list, persisted data for stats, and profit/loss charts.

Added:
- `store.py` — persists each **closed basket** as one "trade round" to
  `data/trades.json` (atomic write). `compute_stats()` returns count, wins,
  losses, win rate, gross profit/loss, net, avg, best/worst, profit factor.
  Unit = a basket (open → grid → close), which matches the +$1 goal.
- `engine.py`:
  - tracks `_round_start` (when a basket first opens) for duration.
  - `_record_and_close()` closes the basket AND appends a record
    (symbol, side, #orders, opened/closed, duration, pnl, outcome, reason).
  - records on target hit, basket stop, AND manual/kill-switch stop (engine
    now owns the close-on-stop so nothing goes unrecorded).
  - exposes live `stats` in `status`.
- `dashboard.py`:
  - `/api/trades` → history (newest first) + stats.
  - `/api/stop` now just signals the engine (engine closes + records).
  - UI: Performance panel with three conic-gradient **progress circles**
    (win rate, gross profit, gross loss), summary KVs, an SVG **cumulative
    P&L chart**, and a scrollable **Trades table**. Pure inline SVG/CSS — no
    extra chart libraries.

Recorded P&L note: uses the combined floating P&L read just before close;
real fills can differ a few cents (spread/slippage). Fine for stats; could be
upgraded later to read realized P&L from MT5 `history_deals_get()`.

Deploy note: restarting the server abandons the engine thread, so before
restarting we **stopped + closed the open basket first** (one position needed
a manual second close — `close_all` retry could be made more robust later).

Verified: all modules import, `/api/trades` returns valid stats, and the new
Performance + Trades sections render (empty state correct: "No baskets closed
yet"). Data appears once a basket closes on a live-on-demo run.

## Step 11 — Resilience: fixed crash bug + auto-reconnect

Owner reported the bot "stopping on disconnect" and asked for auto-reconnect.
Investigation of the server log showed the real cause was **not** the network:

```
PermissionError: [WinError 5] Access is denied:
  'data\trades.json.tmp' -> 'data\trades.json'
  in _record_and_close(... "target")
```

Root cause (a bug from Step 10): the atomic save did `os.replace(tmp, file)`
while the dashboard read the same file every 3s. On Windows, if a read holds
the file at the instant of `os.replace`, it fails with WinError 5. That
exception propagated out of the loop and **killed the engine thread** (twice:
21:07 and 22:04). The trades themselves closed fine in MT5 both times; only the
record was lost and the loop died. First 15 rounds (all wins, +$18.10) were
saved before this hit.

Fixes:
1. **store.py** — reads and writes now share a single reentrant lock (readers
   can't be mid-read during a replace); `os.replace` retries 5× with backoff,
   then falls back to an in-place write; `append_trade` never raises.
   Stress-tested: 200 writes under 8 concurrent readers → **0 errors** (before,
   it raced within a few writes).
2. **engine.py** — every loop iteration runs inside try/except: any error
   (storage, bad tick, MT5 hiccup, network) is logged and the loop continues —
   it can no longer stop the engine. `_record_and_close` also wraps persistence.
3. **Auto-reconnect** (the actual request) — `_ensure_connected()` runs each
   loop: if `mt5.account_info()` is unreadable (link dropped), it calls
   `mt5.shutdown()`+`initialize()` on a capped backoff (3s→30s) until it
   reconnects or a stop is requested, re-selecting the symbol afterwards.
   `mt5_client.py` gained `is_connected()`, `reconnect()`, `ensure_symbol()`.

Trade logic itself is unchanged — `_iterate()` is the old body factored out
verbatim (same entry/grid/exit conditions).

Verified: modules import, no orphaned positions, server restarted, existing 15
records + stats intact (net +$18.10, 100% win rate so far — all on a BUY-only
run; a real adverse trend would test the -$10 stop, so win rate is not yet
meaningful).

## Step 12 — Switched instrument to XAUUSD (gold)

Owner asked to move from the weekend crypto test to the real gold strategy.
Changed two lines in config.py (as designed in Step 11's notes):
- `SYMBOL = "XAUUSD"`  (resolves to `XAUUSDm` on Exness)
- `GRID_STEP = 2.0`    (gold price scale; BTC used 50.0)
Targets unchanged (they are account-$): `PROFIT_TARGET = 1.0`, `BASKET_STOP = -10.0`.

Restarted server; verified config loaded, symbol resolves to `XAUUSDm`
(spread ~$0.26), and existing records preserved (47 rounds, net +$33.66).

**Direction note (owner asked why it started SELLING):** not a code change.
The trend filter is `price > MA50 -> BUY else SELL`. BTC had fallen below its
MA50 (mid 80,322 < MA 81,077) when the new basket opened, so the filter chose
SELL — correct, market-driven behaviour. `_iterate()` direction logic is the
verbatim pre-refactor body.

**Market-hours caveat:** gold is closed on weekends. If START is pressed while
the gold session is closed, expect "no tick" / order rejects until it reopens
(~Sunday evening broker time). For weekend mechanics testing, switch SYMBOL back
to BTCUSD + GRID_STEP 50.0.

## Step 13 — Date filter on the Performance section

Owner wanted to filter performance stats by day (All / Today / Yesterday /
specific day) so each day's basket count, win rate, gross profit/loss, etc.
can be seen separately.

Added:
- `/api/trades?range=all|today|yesterday|YYYY-MM-DD` — filters by the basket's
  local close date and runs `compute_stats()` on just that subset; also returns
  the list of distinct trading days for a dropdown. Dates use the server's
  local date (same machine that wrote the timestamps).
- UI: filter row in the Performance panel header — All / Today / Yesterday
  buttons + a "Pick a day…" dropdown. Selecting one recomputes the circles,
  the summary KVs, the cumulative chart, AND the trades table for that day.
  Header shows the active range, e.g. "PERFORMANCE (TODAY 2026-09-21)".

Deployment approach (no disruption to live trading): verified on a **throwaway
instance on port 5001** (Flask serving the new code, engine NOT started, just
reads trades.json) while the live bot kept running on 5000. Confirmed:
- all = 85 baskets / +$41.53 (days: 09-21, 09-20)
- today = 70 / +$23.43 / 91.4% win / gp +89.14 / gl -65.71
- yesterday = 15 / +$18.10   (70+15=85, 23.43+18.10=41.53 ✓)
Test instance then stopped; live 5000 untouched.

Still to do: restart 5000 to load the filter on the live dashboard — which
closes the open basket first (pending owner's go-ahead).

## Next steps (pending owner)

- [ ] Watch a **DRY_RUN** session to confirm loop logic/logging read correctly.
- [ ] Do a **live-on-DEMO** test (`DRY_RUN = False`, demo account) to see real
      fills, grid additions, and a real basket close at +$1.
- [ ] Tune `GRID_STEP`, `PROFIT_TARGET`, `BASKET_STOP` from demo results.
- [ ] (Later) optional signal/approval mode instead of fully automatic.

