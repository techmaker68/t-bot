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

## Step 14 — Pluggable strategy system + improved trend filter

Data analysis of one gold day (86 baskets, +$20.22) showed the losses were a
DIRECTION problem: all 8 losses were SELL baskets fighting an uptrend (BUY 18/18
won; SELL 60W/8L, net −$1.59). Break-even win rate was 88.8% vs actual 90.7% —
razor thin. Fix = stop opening counter-trend baskets; also, owner wants to trial
multiple strategies and compare them.

Built a strategy framework:
- `strategies/base.py` — `Strategy` base, `Decision` (HOLD/OPEN/ADD/CLOSE), and
  `Context` (market + basket + `ma()`/`worst_entry()` helpers). Strategies decide;
  the engine executes and handles MT5 I/O, recording, reconnect.
- `strategies/grid_trend.py` — **Strategy 1** = the original logic PLUS a
  slope-confirmed trend filter: only BUY if the MA is rising, only SELL if it's
  falling; otherwise open nothing (skip chop/counter-trend). Grid + exits
  unchanged.
- `strategies/__init__.py` — registry (`get_strategy`, `list_strategies`).
- `config.py` — new `STRATEGY = "grid_trend"`, plus `TREND_CONFIRM = True` and
  `TREND_SLOPE_LOOKBACK = 3`.
- `engine.py` — loads the strategy, builds a `Context` each tick, executes the
  returned `Decision`. Dead helpers removed. Every recorded basket now carries a
  `strategy` key (for the upcoming comparison UI).
- `mt5_client.moving_average(period, shift)` — shift lets us read the MA N bars
  back to measure slope.
- `dashboard.py` — header shows the active strategy (name + description tooltip);
  status carries strategy meta even when stopped.

Verified without disturbing the live bot: imports OK; dry-run smoke test ran the
strategy-driven loop and stopped cleanly; a 5-case unit test of `signal()`
confirmed slope confirmation (the two counter-trend cases that caused the losses
now return None/skip; `TREND_CONFIRM=False` reverts to old cross-only). Then
closed the open basket and restarted; strategy live, 111 records preserved
(net +$22.65).

Trade mechanics (grid, exits, recording, resilience) unchanged — only the entry
filter improved and the code reorganised behind the strategy interface.

Pending: per-strategy comparison view on the dashboard (owner will add more
strategies first).

## Step 15 — Split into two strategies (original vs improved)

Owner wanted the ORIGINAL kept exactly as-is and the improved filter isolated in
a separate strategy, so the two can be compared head-to-head.

- `strategies/grid_trend.py` (Strategy 1) reverted to the pure original:
  cross-only trend filter (price vs MA, flips on cross). No slope logic.
- `strategies/grid_trend_confirmed.py` (Strategy 2) — NEW. Subclasses GridTrend
  and overrides ONLY `signal()` to add slope confirmation. `evaluate()` (grid +
  exits) is inherited, so the two are guaranteed identical except the entry
  filter (verified: `GridTrendConfirmed.evaluate is GridTrend.evaluate` == True).
- `config.py` — removed the now-redundant `TREND_CONFIRM` toggle (the choice is
  the strategy). `STRATEGY` lists both; set active = `grid_trend_confirmed`.
- Comparison test confirmed v1 takes the counter-trend cases (SELL below rising
  MA, BUY above falling MA) while v2 skips them; both agree on clean trends.

Deployed (no open basket at the time): restarted, v2 active, 111 records
preserved. Switching to v1 = change STRATEGY back and restart.

## Step 16 — Performance section is now per-strategy

Owner noticed the Performance stats showed ALL trades regardless of strategy —
a new strategy should start with zero data. Fixed.

- `/api/trades` now takes `?strategy=all|<key>` (default = the active strategy
  from config). Combined with the existing date filter.
- The 111 pre-tagging records are attributed to Strategy 1 (`grid_trend`) since
  that was the original logic (`_trade_strategy` treats untagged as grid_trend).
- Response also returns the registered strategies with per-strategy basket
  counts and which one is active, for the selector.
- UI: a strategy dropdown added to the Performance filter row; the header label
  now reads "· <strategy> · <when>". On load it defaults to the active strategy.
- Verified: default view (active = grid_trend_confirmed) shows **0 baskets**;
  grid_trend shows the 111-basket history (+$22.65, 90.1%); "all" shows 111.

Foundation for the future side-by-side comparison panel (data is now sliceable
per strategy).

## Step 17 — Full verification pass (before comparison panel)

Owner asked to confirm all logic works with the new strategy active, no bugs,
before building anything else. Ran (no live orders placed):

- **Decision branches (9/9 pass)** for Strategy 2: open BUY/SELL on confirmed
  trend, skip counter-trend, close on target, close on stop, add grid on
  BUY & SELL, hold when price barely moved, hold at MAX_TRADES.
- **Engine integration (dry-run):** loads v2, loops, recovers from an injected
  fault (keeps running), clean stop; thread ends and flags reset.
- **Recording/tagging:** `_record_and_close` writes a correct record tagged
  `grid_trend_confirmed` (trades.json backed up + restored, 111 preserved).
- **API + filter matrix:** all endpoints 200; v2=0 baskets, v1=111 (+$22.65),
  v1 today=96 (+$4.55), v1 yesterday=15 (+$18.10; 96+15=111 ✓), all=111.
- **Status:** v2 active, XAUUSD, armed/stopped.

Conclusion: all logic sound with v2. Only remaining real-world confirmation is a
live-on-demo START (real fills) — logic itself fully proven in isolation.

## Step 18 — Strategy 3: tighter -$5 stop + per-strategy tunables

Owner: create Strategy 3 = Strategy 2 but halve the basket stop (-$10 -> -$5),
since a -$10 stop vs +$1 target means one loss ≈ 10 wins.

Made strategy tunables overridable per strategy:
- `GridTrend` now reads target/stop/grid/max via `self._p(attr, cfg_name)` —
  a class attribute override (None) falls back to config.py. Added `params()`
  returning the effective values.
- `strategies/grid_trend_tight.py` (Strategy 3) — subclasses GridTrendConfirmed,
  sets ONLY `basket_stop = -5.0`. Inherits v2's signal + evaluate unchanged
  (verified: `signal`/`evaluate` are the same objects; only the stop differs;
  at -$6 v2 holds while v3 closes).
- Engine + dashboard now display the ACTIVE strategy's effective params, so the
  Targets panel shows -$5 when v3 is active (not the config -$10).
- config `STRATEGY = "grid_trend_tight"` (active). Selector shows v1=111, v2=15,
  v3=0.

Hypothesis to test: smaller loss (-$5) lowers the break-even win rate, but the
tighter stop should fire more often (cutting baskets that would have recovered),
so win rate should drop. Net effect is the experiment.

## Step 19 — Strategy 4: progressive (pyramiding) lots

Data verdict on Strategy 3 (-$5 stop): clearly worse — 45.5% win, net -$27, PF
0.19. The tight stop strangled the grid before it could recover (all losses were
2-order baskets stopped at ~-$5). So the coupling of stop and grid matters.

Owner's next idea (Strategy 4): keep Strategy 2's slope filter and -$10 stop, but
widen the grid to $4 AND make lots progressive — 0.01, 0.02, 0.03, ... (+0.01 per
grid level). Bigger deep lots => a small reversal moves basket P&L more => reach
+$1 faster.

Implemented per-trade lot sizing in the framework:
- `Decision` gained a `lot` field; `Decision.open/add` take a lot.
- `GridTrend.lot_for(index)` = base_lot + (index-1)*lot_step (flat by default,
  lot_step=0). `params()` exposes a LOT display ("0.01+0.01/lvl").
- `evaluate()` passes `lot_for(1)` on open and `lot_for(count+1)` on each grid add.
- `mt5_client.open_trade(symbol, direction, lot)` and `engine._open(..., lot)`
  now place the decision's volume (defaults to config.LOT).
- `strategies/grid_trend_progressive.py` (Strategy 4): grid_step=4.0,
  basket_stop=-10.0, lot_step=0.01. Inherits v2 slope signal + shared evaluate.

Verified: v1/v2/v3 stay flat (0.01 each); v4 lots = [0.01,0.02,0.03,0.04,0.05];
decision carries the right lot per level (open 0.01, add-2nd 0.02, add-3rd 0.03);
engine loads v4 (grid $4, stop -$10), recovers from injected fault, tags
`grid_trend_progressive`; dashboard shows the progressive LOT. Deployed; selector
v1=111, v2=15, v3=13, v4=0.

Risk noted to owner: progressive lots are higher-intensity (martingale-ish) —
faster recoveries but a losing basket burns to the -$10 stop quicker and total
exposure at depth is larger (0.01+..+0.10 = 0.55 lot at 10 trades).

## Step 20 — Test on EUR/USD (forex major)

Owner paused the level-fade idea (Strategy 5) to test the existing strategy on a
different symbol, EUR/USD. (Also clarified: the trend filter is MA-50 on M5 =
~4 hours, NOT 50 days.)

EURUSDm specs: price ~1.1485, spread 0.8 pip ($0.08/0.01 lot), 0.01 lot = $0.10/
pip, so $1 ≈ 10 pips on 0.01 lot (1 pip on a full 0.10 basket). Market live.

Config: SYMBOL=EURUSD (→ EURUSDm), GRID_STEP=0.0010 (10 pips) — profit target /
stop unchanged (account $). STRATEGY set to grid_trend_confirmed (v2), NOT v4:
v4's grid is hard-coded to $4 (gold) and EUR/USD never moves 4.0, so v4 would
never grid. v2 reads grid from config, so it rescales cleanly. Deployed.

Known caveat: trades are tagged by strategy, not symbol, so new EUR/USD v2
baskets will mix with the 15 gold v2 baskets in the stats. Records DO carry a
`symbol` field — a dashboard symbol-filter (mirroring the strategy filter) would
isolate EUR/USD; offered, pending owner.

## Step 21 — BUG: duplicate JS var broke the whole dashboard (fixed)

Symptom: clicking START did nothing; TARGETS/CONFIG showed "—"; console:
`Uncaught SyntaxError: Identifier 'want' has already been declared` and
`act is not defined`.

Cause: Step 16 (strategy dropdown) added a `const want` in `refreshTrades()`,
but Step 13 (day dropdown) already had a `const want` in the same function. Two
`const` with the same name in one scope = SyntaxError, which aborts the ENTIRE
inline <script>, so NO handler (act/refresh/...) is defined. Latent since Step
16 — it only bites a FRESHLY loaded page, so stale/cached tabs kept working,
which is why it went unnoticed until a hard refresh on the EUR/USD change.

Fix: renamed the strategy one to `wantStrat`.

Process lesson: Step 17-style verification was BACKEND-ONLY (Python + API), so it
missed a frontend break. Verification must now ALSO load the page and check the
browser console + that key functions (`act`, `refresh`) are defined and stats
populate. Verified in-browser this time: no syntax error, TARGETS populated,
`typeof act === 'function'`, strategy dropdown lists all 4 (v1=111, v2=15,
v3=13, v4=11). User must hard-refresh their tab to get the fixed page.

## Step 22 — Per-symbol filter on Performance

Owner: after switching to EUR/USD the Performance still showed gold data (v2
stats mixed symbols). Added a symbol filter mirroring the strategy filter.

- `/api/trades` now takes `?symbol=all|<symbol>`, default = the ACTIVE symbol
  (a present record symbol matching config.SYMBOL, e.g. EURUSD->EURUSDm). Combined
  with strategy + date filters. Strategy-dropdown counts now respect the symbol
  filter and vice-versa; returns `symbols` list + `active_symbol`.
- UI: a symbol dropdown left of the strategy dropdown; header label now reads
  "· <symbol> · <strategy> · <when>". Defaults to active symbol on load
  (renamed init flag stratInit -> filtInit, added curSym).

Verified (backend + BROWSER this time, per the new process): API default view =
EURUSDm/v2 = 1 basket (+$0.04), not the 15 gold baskets; symbol counts
XAUUSDm=15, EURUSDm=1, BTCUSDm=0 (within v2); 15+1=16 all-symbol v2, 151 all/all.
In-browser: no console syntax errors, `typeof act/pickSym === 'function'`, symbol
dropdown shows [All(16), BTCUSDm(0), EURUSDm(1)●, XAUUSDm(15)] with EURUSDm
selected, label "· EURUSDm · Grid Trend + Slope (v2) · all time", baskets=1.

## Step 23 — Strategy 5: half-scale target/stop ($0.50 / -$5)

Owner: EUR/USD is slow, so lower the target to $0.50 — and (agreed) lower the
stop to -$5 too, keeping the same 1:10 ratio (avoids Strategy 3's mistake of
cutting only the stop). Noted the trade-off: smaller/faster wins, and if you cut
target alone the break-even win rate jumps to ~95%; halving both keeps it ~91%.

- `strategies/grid_trend_half.py` (Strategy 5): subclasses GridTrendConfirmed,
  overrides profit_target=0.5, basket_stop=-5.0. Inherits v2 signal + shared
  evaluate; grid still from config (0.0010 for EUR/USD).
- Registered; config STRATEGY=grid_trend_half.

Verified backend + browser (per process): decisions close at +$0.50 / -$5, hold
at +$0.40 / -$4, entry still slope-confirmed; engine recovers from injected
fault; record tagged grid_trend_half + EURUSDm; API default view = v5/EURUSDm =
0 baskets. In-browser: no JS errors, Targets show +$0.5/-$5, chip + label show
v5, strategy dropdown lists all 5 (v5 ●), symbol EURUSDm, baskets=0.

## Step 24 — Back to gold with v2 (EUR/USD too slow)

Owner found EUR/USD too slow for scalping; switched back to gold with Strategy 2.
Config: SYMBOL=XAUUSD (→XAUUSDm), GRID_STEP=2.0, STRATEGY=grid_trend_confirmed
(target/stop stay +$1/-$10 from config; v2 has no overrides).

Verified backend + browser: resolves XAUUSDm; decisions pass at gold scale;
no JS errors; Targets show +$1/-$10/$2; symbol filter auto-defaults to XAUUSDm
so the gold v2 history (15 baskets, +$2.63) is shown again. Stopped/armed.

## Next steps (pending owner)

- [ ] Watch a **DRY_RUN** session to confirm loop logic/logging read correctly.
- [ ] Do a **live-on-DEMO** test (`DRY_RUN = False`, demo account) to see real
      fills, grid additions, and a real basket close at +$1.
- [ ] Tune `GRID_STEP`, `PROFIT_TARGET`, `BASKET_STOP` from demo results.
- [ ] (Later) optional signal/approval mode instead of fully automatic.

