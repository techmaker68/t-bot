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
#
# Profit is reported in USD by MT5, so PROFIT_TARGET/BASKET_STOP work on either;
# only GRID_STEP must match the instrument's price scale.
SYMBOL = "BTCUSD"

# MetaTrader timeframe used ONLY for the trend filter (direction choice).
# Options: "M1", "M5", "M15". M1 = react fast, M5 = steadier direction.
TIMEFRAME = "M5"


# ─────────────────────────────────────────────────────────────────────────────
# THE STRATEGY NUMBERS
# ─────────────────────────────────────────────────────────────────────────────

LOT = 0.01                 # lot size PER individual trade
MAX_TRADES = 10            # maximum trades open at once (grid depth cap)

# Grid spacing, in GOLD PRICE dollars. The bot adds the next 0.01 trade only
# after price has moved this far AGAINST the open basket since the last entry.
# Example: 2.0 means "add another trade every $2.00 gold moves against us".
# Gold: ~2.0.  Bitcoin moves in hundreds, so use ~50.0 for the BTCUSD test.
GRID_STEP = 50.0

# Take-profit for the WHOLE basket combined, in ACCOUNT dollars.
# When (sum of all open trades' profit) >= this, the bot closes everything.
PROFIT_TARGET = 1.0

# Hard stop for the WHOLE basket combined, in ACCOUNT dollars (negative number).
# When combined P&L <= this, the bot closes everything to cap the loss.
BASKET_STOP = -10.0

# Trend filter: simple moving-average period on TIMEFRAME candles.
# Price above the MA -> only BUY baskets. Below -> only SELL baskets.
TREND_MA_PERIOD = 50


# ─────────────────────────────────────────────────────────────────────────────
# EXECUTION / HOUSEKEEPING
# ─────────────────────────────────────────────────────────────────────────────

LOOP_SECONDS = 2           # how often the main loop runs (seconds)
MAGIC = 20260920           # ID stamped on our trades so we never touch others
DEVIATION = 30             # max price slippage allowed, in points
COMMENT = "xau-basket-scalper"
