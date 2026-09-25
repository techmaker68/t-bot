"""
config.py — ALL tunable settings for the XAU/USD basket scalper live here.

Change values in THIS file only. Nothing here places trades; bot.py reads it.
Read every comment before you touch a number — some settings risk real money.
"""

# ─────────────────────────────────────────────────────────────────────────────
# SAFETY SWITCHES  (read these first)
# ─────────────────────────────────────────────────────────────────────────────

# DRY_RUN = True  -> the bot connects and does ALL its thinking/logging but
#                    NEVER actually sends an order. Use this to watch behaviour
#                    safely. Set to False only when you want it to really trade.
DRY_RUN = False

# Extra guard: refuse to run on a real (non-demo) account unless you flip this.
# The bot detects demo vs real from the account and stops if this is False on a
# live account. Keep it False until you have tested thoroughly on demo.
ALLOW_LIVE_ACCOUNT = False

# A "kill switch" file. If a file with this name appears in the project folder,
# the bot closes the basket and stops on its next loop. Create it any time to
# stop the bot cleanly from outside (e.g. `type nul > STOP` in the folder).
KILL_SWITCH_FILE = "STOP"


# ─────────────────────────────────────────────────────────────────────────────
# INSTRUMENT
# ─────────────────────────────────────────────────────────────────────────────

# Exness often suffixes symbols (e.g. "XAUUSDm"). The bot tries this exact name
# first, then auto-searches for a match if missing.
#
#   Gold (weekday) strategy:   SYMBOL = "XAUUSD"   with GRID_STEP = 2.0
#   Crypto (weekend) test:     SYMBOL = "BTCUSD"   with GRID_STEP = 50.0
#   Forex major test:          SYMBOL = "EURUSD"   with GRID_STEP = 0.0010 (10 pips)
#
# Profit is reported in USD by MT5, so PROFIT_TARGET/BASKET_STOP work on either;
# only GRID_STEP must match the instrument's price scale.
SYMBOL = "XAUUSD"

# MetaTrader timeframe used ONLY for the trend filter (direction choice).
# Options: "M1", "M5", "M15". M1 = react fast, M5 = steadier direction.
TIMEFRAME = "M5"


# ─────────────────────────────────────────────────────────────────────────────
# STRATEGY SELECTION
# ─────────────────────────────────────────────────────────────────────────────

# Which strategy to run. Each strategy lives in strategies/<name>.py and is
# registered in strategies/__init__.py by its `key`.
#   "grid_trend"            -> Strategy 1: ORIGINAL trend-filtered grid (cross-only).
#   "grid_trend_confirmed"  -> Strategy 2: same grid, MA-slope-confirmed entries
#                              (skips counter-trend baskets — the "real fix").
#   "grid_trend_tight"      -> Strategy 3: same as Strategy 2 but a tighter -$5
#                              basket stop (vs -$10) to cut losses sooner.
#   "grid_trend_progressive"-> Strategy 4: Strategy 2 with $4 grid, -$10 stop, and
#                              progressive lots (0.01, 0.02, 0.03 ... +0.01/level).
#   "grid_trend_half"       -> Strategy 5: Strategy 2 scaled down, +$0.50 target
#                              and -$5 stop (for slow markets like EUR/USD).
#   "grid_trend_fast1h"     -> Strategy 6: Strategy 2 with a 1-hour trend MA
#                              (12 on M5) instead of ~4h.
#   "grid_trend_fast30m"    -> Strategy 7: Strategy 2 with a 30-min trend MA
#                              (6 on M5), the fastest trend variant.
#   "hedge_recovery"        -> Strategy 8: grids the core, then hedges the losing
#                              side and HARVESTS hedge profits; +$1 / -$15.
#   "hedge_breakeven"       -> Strategy 9: like v8 but hedges stack as pure cushion
#                              and close at BREAK-EVEN (no profit); +$1 / -$15.
# Switch here and restart. Every trade is tagged with the strategy that made it,
# so the dashboard can compare them.
STRATEGY = "grid_trend_fast30m"


# ─────────────────────────────────────────────────────────────────────────────
# THE STRATEGY NUMBERS
# ─────────────────────────────────────────────────────────────────────────────

LOT = 0.01                 # lot size PER individual trade
MAX_TRADES = 10            # maximum trades open at once (grid depth cap)

# Grid spacing, in GOLD PRICE dollars. The bot adds the next 0.01 trade only
# after price has moved this far AGAINST the open basket since the last entry.
# Example: 2.0 means "add another trade every $2.00 gold moves against us".
# Gold: ~2.0.  Bitcoin: ~50.0.  EUR/USD moves in tiny 0.0001 pips: 0.0010 = 10 pips.
GRID_STEP = 2.0

# Take-profit for the WHOLE basket combined, in ACCOUNT dollars.
# When (sum of all open trades' profit) >= this, the bot closes everything.
PROFIT_TARGET = 1.0

# Hard stop for the WHOLE basket combined, in ACCOUNT dollars (negative number).
# When combined P&L <= this, the bot closes everything to cap the loss.
BASKET_STOP = -30.0

# Trend filter: simple moving-average period on TIMEFRAME candles.
# Price above the MA -> BUY bias. Below -> SELL bias.
TREND_MA_PERIOD = 50

# How many bars back to measure the MA slope over, for the slope-confirmed
# strategy (grid_trend_confirmed). Bigger = steadier/slower confirmation.
# (Strategy 1 "grid_trend" ignores this — it's cross-only.)
TREND_SLOPE_LOOKBACK = 3


# ─────────────────────────────────────────────────────────────────────────────
# EXECUTION / HOUSEKEEPING
# ─────────────────────────────────────────────────────────────────────────────

LOOP_SECONDS = 1           # how often the main loop runs (seconds) — 1s reduces stop overshoot on fast moves
NEW_BASKET_DELAY_SEC = 2   # wait this many seconds after a basket closes before opening a NEW basket (0 = off; manual orders ignore it)
MAGIC = 9232601           # ID stamped on our trades so we never touch others
DEVIATION = 30             # max price slippage allowed, in points
COMMENT = "xau-basket-scalper"


# ─────────────────────────────────────────────────────────────────────────────
# DASHBOARD HOSTING  (only matters when you serve the web UI to another machine)
# ─────────────────────────────────────────────────────────────────────────────

# "127.0.0.1" = local only (safe default; view via RDP on the server).
# "0.0.0.0"   = reachable over the network / by a tester. If you set this,
#               ALSO set DASHBOARD_PASSWORD below and open the port only to the
#               tester (firewall) or serve it through a tunnel (ngrok/Cloudflare).
DASHBOARD_HOST = "127.0.0.1"
DASHBOARD_PORT = 5000

# Blank = no login (fine for local/RDP use). Set a shared password to require a
# login on EVERY page/route — do this whenever DASHBOARD_HOST is not 127.0.0.1.
DASHBOARD_PASSWORD = "tradebot666"
