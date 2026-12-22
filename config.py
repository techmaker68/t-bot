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
ALLOW_LIVE_ACCOUNT = True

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
#   "ema200_trend"          -> EMA200 Trend: single trade on M1, long above the
#                              EMA200 / short when a candle closes below it; exits
#                              on trend flip or basket stop. No grid. Standalone —
#                              set TIMEFRAME=M1 when running this one.
#   "hedge_recovery"        -> Strategy 8: grids the core, then hedges the losing
#                              side and HARVESTS hedge profits; +$1 / -$15.
#   "hedge_breakeven"       -> Strategy 9: like v8 but hedges stack as pure cushion
#                              and close at BREAK-EVEN (no profit); +$1 / -$15.
# Switch here and restart. Every trade is tagged with the strategy that made it,
# so the dashboard can compare them.
STRATEGY = "grid_basket_scalp"


# ─────────────────────────────────────────────────────────────────────────────
# THE STRATEGY NUMBERS
# ─────────────────────────────────────────────────────────────────────────────

LOT = 0.01                 # lot size PER individual trade
# Progressive/pyramiding lot increment for GRID strategies: how much bigger each
# DEEPER grid trade is than the previous one. 0.0 = flat (every grid trade the
# same size). 0.01 = 0.01, 0.02, 0.03 ... (+1 base lot per level). Only grid
# strategies use it; single-position strategies (e.g. Trend Ride) ignore it.
# WARNING: >0 is averaging down — it puts the most size on when the trade is most
# against you, which amplifies the big losing baskets. Backtest before using.
LOT_STEP = 0.0
MAX_TRADES = 10            # maximum trades open at once (grid depth cap)

# Grid spacing, in GOLD PRICE dollars. The bot adds the next 0.01 trade only
# after price has moved this far AGAINST the open basket since the last entry.
# Example: 2.0 means "add another trade every $2.00 gold moves against us".
# Gold: ~2.0.  Bitcoin: ~50.0.  EUR/USD moves in tiny 0.0001 pips: 0.0010 = 10 pips.
GRID_STEP = 50.0

# Take-profit for the WHOLE basket combined, in ACCOUNT dollars.
# When (sum of all open trades' profit) >= this, the bot closes everything.
PROFIT_TARGET = 1.0

# UNIVERSAL basket profit-target override (ACCOUNT dollars), dashboard-editable and
# applied live to EVERY strategy. 0 = each strategy keeps its own profit_target
# default; any value > 0 forces that target for whatever strategy is running. The
# engine pushes it onto the active strategy each cycle (like the basket stop).
BASKET_PROFIT_TARGET = 0.0

# Hard stop for the WHOLE basket combined, in ACCOUNT dollars (negative number).
# When combined P&L <= this, the bot closes everything to cap the loss.
BASKET_STOP = -10.0

# Basket-stop mode an instance STARTS in (the dashboard can still change it live).
#   "off"     -> NO bot-side stop (the strategy's catastrophe cap is disabled). A
#                runaway basket is then only ever closed by the broker's margin
#                stop-out or by you — at a loss you do not control. Blow-up risk.
#   "default" -> use the active strategy's built-in basket_stop.
BASKET_STOP_DEFAULT_MODE = "off"

# UNIVERSAL basket STOP-LOSS override (ACCOUNT dollars, NEGATIVE), dashboard-editable
# and applied live to EVERY strategy — the loss-side twin of BASKET_PROFIT_TARGET.
# When combined open P&L <= this, the WHOLE basket is closed. 0 = OFF (the mode-based
# "stop control" above governs instead, unchanged); any value < 0 forces that hard $
# stop for whatever strategy is running, OVERRIDING the stop-control mode (so it works
# even when the stop control is set to "off"). The engine pushes it onto the active
# strategy each cycle, exactly like BASKET_PROFIT_TARGET.
BASKET_STOP_LOSS = 0.0

# --- DAILY P&L LIMITS (per instance; each instance tracks its own) ---
# Once the day's REALIZED P&L (sum of CLOSED baskets since the last reset) reaches
# DAILY_PROFIT_TARGET, this instance stops opening NEW baskets for the rest of the
# day — any basket already open is left to finish normally. DAILY_LOSS_LIMIT does the
# same on the downside. The day resets at DAILY_RESET_HOUR_PKT (Pakistan time, UTC+5),
# where the realized counter zeroes and trading resumes. Other instances are
# unaffected (separate processes). Set a limit to 0 to turn THAT limit OFF.
DAILY_PROFIT_TARGET = 50.0   # stop new baskets after +$ realized today; 0 = OFF
DAILY_LOSS_LIMIT    = 0.0    # stop new baskets after -$ realized today (negative); 0 = OFF
DAILY_RESET_HOUR_PKT = 8     # the daily cycle boundary (PKT): the realized counter
                             # zeroes here AND a target-stopped instance RESUMES here.
                             # 8 = 8am PKT, so after hitting the target an instance waits
                             # until 8am next day, then scalps again until the target.
                             # NOTE: this only controls reset/resume — it does NOT stop
                             # the bot trading overnight on days it has not hit the target
                             # (that would need a separate trading-hours window).

# Trend filter: simple moving-average period on TIMEFRAME candles.
# Price above the MA -> BUY bias. Below -> SELL bias.
TREND_MA_PERIOD = 50

# EMA trend filter length, in TIMEFRAME candles. Used by the EMA200 Trend
# strategy ("ema200_trend"):
# when the latest CLOSED candle is above this EMA the trend is BULLISH (BUY),
# when a candle closes below it the trend is BEARISH (SELL). 200 on M1 = the
# classic 200-period EMA. Only strategies that use an EMA read this; MA-based
# strategies ignore it.
TREND_EMA_PERIOD = 200

# Re-entry pullback cooldown for the EMA200 Trend strategy, in PRICE dollars.
# After a same-direction exit it waits for price to pull back this far before
# re-opening the same side (buy the dip in an uptrend / sell the rip in a
# downtrend). A trend flip opens the opposite side immediately. 0 = disabled
# (re-enter right away). Backtest-tuned to ~$8 on gold M5. Only the EMA200 Trend
# strategy reads this.
REENTRY_PULLBACK = 8.0

# Trailing profit-lock for the EMA200 Trend strategy, in account dollars.
# TRAIL_START = profit that ARMS the lock; TRAIL_GIVEBACK = how much it may give
# back from the peak before it closes. Backtest-tuned to 2.5 / 0.5 on gold M5.
# TRAIL_START = 0 disables the lock (ride to the trend flip / stop = "flip-only").
# Only the EMA200 Trend strategy reads these.
TRAIL_START = 2.5
TRAIL_GIVEBACK = 0.5

# Trailing profit-lock for the BASKET-SCALP strategies (grid_basket_scalp_layered
# and *_pd), in account dollars — these are the UI-editable "Trailing" controls.
#   BASKET_TRAIL_ENABLED  off -> plain fixed +profit_target take (no trailing)
#   BASKET_TRAIL_ARM      profit that ARMS the trail; once armed it rides and closes
#                         when profit gives back BASKET_TRAIL_GIVEBACK from its peak
#   BASKET_TRAIL_FLOOR    pre-arm lock: if profit reaches the floor but not the arm,
#                         then fades back to it, close at the floor
# INVARIANT: BASKET_TRAIL_ARM - BASKET_TRAIL_GIVEBACK >= BASKET_TRAIL_FLOOR
# (so an armed basket can never close BELOW the floor).
BASKET_TRAIL_ENABLED = True
BASKET_TRAIL_ARM = 3.4
BASKET_TRAIL_GIVEBACK = 1.0
BASKET_TRAIL_FLOOR = 2.4

# RANGE-SCALP v2 leg count (grid_range_scalp_break_v2 / grid_range_scalp_ma_v2 only).
# How many 0.01-lot legs each basket bursts and caps at. Fewer legs = smaller loss
# when the range breaks (the break is the stop): with a $20 range the break loss is
# roughly  (range/2) x legs  ->  2 legs ~= -$20, 6 legs ~= -$60. Dashboard-editable
# (Config tab), applied live. Only the v2 range strategies read it; everything else
# ignores it. 6 = the default (lower it live from the dashboard if you want fewer).
RANGE_BURST = 6

# HYBRID BASKET leg count (grid_basket_scalp_hybrid + ..._ma210_hybrid only). How
# many 0.01-lot legs a hybrid basket opens AT ONCE on entry (burst). The cap stays
# UNIVERSAL basket burst-legs override: how many legs the engine opens AT ONCE on a
# basket OPEN, for EVERY strategy. 0 = each strategy keeps its own burst_open default
# (e.g. Grid Basket Scalp = 6, the hybrids = 1 trickle). Any value 1..10 forces that
# many legs for whatever strategy is running (capped at the strategy's max_trades).
# Dashboard-editable (Config tab), applied live at basket open.
BASKET_BURST = 0

# RECENT-RANGE SCALP leg count (grid_recent_range_scalp only). How many 0.01-lot
# legs each basket stacks (and caps at). 1 = single leg = the best/safe config
# (backtests PF ~0.98-1.00 at 1 leg; MORE legs amplify the loss — burst 6 hit a
# -$1022 basket). Dashboard-editable (Config tab), applied live. Only this one
# strategy reads it; everything else ignores it.
RECENT_RANGE_BURST = 1

# TREND RIDER stop (strategy 'trend_rider' only). The small, bounded floating-$ loss
# at which the single position is cut ("basket stop" in the UI). NEGATIVE $. This is
# the stoppable-loss half of the positive-skew edge — the winner is left uncapped
# (rides to the trend flip), only the loss is capped here. Dashboard-editable (Config
# tab), applied live. Only trend_rider reads it; every other strategy ignores it.
# -5.0 = the validated default (backtests: -2 to -8 all PF ~1.11-1.14).
TREND_RIDER_STOP = -5.0

# How many bars back to measure the MA slope over, for the slope-confirmed
# strategy (grid_trend_confirmed). Bigger = steadier/slower confirmation.
# (Strategy 1 "grid_trend" ignores this — it's cross-only.)
TREND_SLOPE_LOOKBACK = 3

# ADX trend-strength ENTRY filter — fleet-wide ON/OFF switch (dashboard-editable).
# When True, strategies that declare an `adx_min` (currently ADX(14) ≥ 30 on M5, set
# on the basket-scalp variants that backtested better WITH the filter) only OPEN a
# new basket or ADD a grid leg while the market is trending (ADX above the threshold);
# EXITS are never blocked. Backtesting showed ADX ≥ 30 pushes 5 variants' PF above 1
# in-sample (layered_pd 1.12, recent-range 1.11, swing-flip 1.09, structure 1.08,
# grid_basket_scalp 1.05) and reduces the loss on others — BUT those are per-second
# scalpers measured on M5 bars, so treat the >1 PFs as UNVALIDATED until tick-replay.
# Set False to disable the filter on EVERY strategy at once (back to raw entries).
# Each strategy's own adx_min (shown per-strategy on the dashboard) stays in code.
ADX_FILTER_ENABLED = True

# ─── SuperTrend AI (adaptive clustering) — strategy-specific knobs ───
# Only the "supertrend_ai" strategy reads these; every other strategy ignores them.
#
# TREND-FLIP EXIT. When True, an open basket is CLOSED the moment the SuperTrend-AI
# signal flips against it (was BUY, trend turns SELL, or vice versa) — "one scalp per
# signal, cut on the flip", the only positive-skew config found in testing. When False
# the basket is held to +profit_target / basket_stop like the clip-style scalpers (a
# trend cross does NOT close it). Dashboard-editable, applied live.
#   NOTE: the flip-exit was only NET-POSITIVE at 1 leg; at 3/6 legs the flip realizes a
#   multiple of the loss and goes negative — run with Basket legs = 1 for the tested edge.
STAI_FLIP_EXIT = True
#
# SIGNAL-STRENGTH SELECTOR. The SuperTrend-AI tag prints a strength 0..9 (higher =
# stronger trend). This gates NEW basket entries by that number:
#   0  -> take ALL signals (no strength filter)
#   1  -> only open when the signal's strength is >= 1
#   2  -> only open when strength >= 2   ... and so on.
# It gates ENTRIES only — it never blocks an exit, and a weak flip STILL cuts an open
# basket (the flip-exit uses raw direction). Dashboard-editable, applied live.
#   (Research note: higher thresholds trim signal count fast — ~26% of signals are >=4,
#   ~4% are >=6 — without improving net on gold; useful mainly to be more selective.)
STAI_STRENGTH_MIN = 0

# --- SuperTrend AI v2 (filtered) ---------------------------------------------------
# Same adaptive SuperTrend direction, plus a signal-timing switch, entry filters and a
# FIXED take-profit (not the flip). All live-editable.
STAIV2_SIGNAL_MODE = "close"   # "close" = act on the confirmed bar close (non-repaint);
                               # "intrabar" = act when live price crosses the stop (repaints).
STAIV2_STRUCTURE   = "single"  # "single" = one position; "basket" = stack up to STAIV2_MAX_LEGS.
STAIV2_REQUIRE_STEP = True     # only OPEN while the trailing stop is actively STEPPING in the
                               # trade's direction (rising for BUY / falling for SELL). Blocks
                               # flat bars AND the fresh-flip bar until the line genuinely moves.
STAIV2_DI_FILTER   = True      # only OPEN when the DMI gap confirms momentum in the trade's dir.
STAIV2_DI_TF       = "M5"      # timeframe for the DI confirmation.
STAIV2_DI_PERIOD   = 14        # DMI DI+/DI- period.
STAIV2_MAX_LEGS    = 6         # basket legs (only used when STRUCTURE = "basket").
STAIV2_FLAT_REVERSION = "off"  # "off" | "converge" | "cross". When the stop is FLAT, open a
                               # reversion trade instead of sitting out: "converge" = the DI lines
                               # came close together (fade the stalled trend); "cross" = the DI
                               # lines actually crossed (trade the side taking control).
                               # Countertrend/experimental — OFF by default; validate by backtest.
STAIV2_DI_CONVERGE_GAP = 8.0   # convergence mode: |DI+ - DI-| below which the lines count as
                               # "converged" (and must be narrowing). Smaller = stricter.
# Profit exit: v2 uses the GLOBAL 'Trailing Profit' control (BASKET_TRAIL_ARM / _GIVEBACK /
# _FLOOR / _ENABLED) — no v2-specific trailing knobs. Backtest best (gold, London window):
# arm 1 / give-back 0.75 / floor 0.25 -> banks a +$10 peak at ~+$9.25, never a loss.
STAIV2_START_HOUR   = 0        # PKT session start (0-23). 0 with flat 24 = all hours (window off).
STAIV2_FLAT_HOUR    = 24       # PKT force-flat hour (1-24). 8 / 14 = the London window (8am-2pm PKT).
# Exit = the STANDARD dashboard basket controls (Basket profit target / Basket stop / Trailing),
# engine-managed like every other basket. No separate v2 TP/stop.

# --- SuperTrend AI v3 (strength-ride + ratchet lock) -------------------------------
# Single-position TREND RIDE on the ST-AI direction (one trade per flip-to-flip leg),
# gated by signal STRENGTH, exited by a ratcheting milestone LOCK + hard stop. v3 uses
# ONLY these knobs for its exit (NOT the Basket target / Basket stop / Trailing controls).
# Validated config (gold 0.01 lot): str>=4, arm $4, give-back $4, hard-stop -$8 — first
# gold config to pass walk-forward AND cold out-of-sample. DEMO / forward-test only.
STAIV3_STR_MIN   = 4           # only OPEN when ST-AI signal strength (0–9) >= this. 0 = take every
                               # flip. The key filter: strong signals only, skip the chop whipsaws.
STAIV3_ARM       = 4.0         # ratchet LOCK arms once floating profit ($) peaks past this. 0 = off
                               # (ride to the opposite flip with no profit lock).
STAIV3_GIVEBACK  = 4.0         # once armed, close when profit gives back this many $ from the peak.
                               # GIVEBACK = ARM reproduces the milestone ladder (lock BE, +arm, ...).
                               # In CHANDELIER mode this is the trail distance (from entry).
STAIV3_LOCK_FROM_ENTRY = False # CHANDELIER mode. False = ratchet (trail arms only after +$ARM peak).
                               # True = the $GIVEBACK trail is LIVE FROM ENTRY (ignores ARM) — it also
                               # cuts a loser at ~ -$GIVEBACK. Backtest: higher PF (1.60 vs 1.42) + half
                               # the drawdown, BUT a much tighter/more slippage-sensitive exit —
                               # forward-test vs the default before trusting. Validated trail: $4.
STAIV3_HARD_STOP = -8.0        # catastrophe stop ($, negative). 0 = off. Mandatory on a ride.

# ─── v3 STRENGTH-3 TIER (optional, OFF by default) ───
# Also take the weaker strength-3 flips, but hand them a TIGHTER "grab-and-run" lock (default
# $2 arm / $2 give-back) because they are lower-confidence; strength>=STAIV3_STR_MIN keeps the
# normal arm/give-back above. Backtest verdict: helps a little on the practice (Dukascopy) data
# but is a slight DRAG on the real Exness feed — NOT a proven edge. Left OFF; forward-test on demo.
STAIV3_TIER3_ENABLED  = False   # master toggle. False = v3 unchanged (strength>=STAIV3_STR_MIN only).
STAIV3_TIER3_STR_MIN  = 3       # when ON, ALSO open on flips with strength >= this (and < STAIV3_STR_MIN).
STAIV3_TIER3_ARM      = 2.0     # ratchet ARM ($) for these weak-tier trades (tighter than the strong arm).
STAIV3_TIER3_GIVEBACK = 2.0     # ratchet GIVE-BACK ($) for weak-tier trades. The hard stop is shared.


# --- Signal Forge (Thu/Fri trend confluence) ---------------------------------------
# Strategy 'signal_forge' only. The day-of-week ENTRY filter: when True (default), the
# strategy only OPENS on Thursday & Friday (UTC) — the validated late-week edge (Thu/Fri
# were positive in both walk-forward halves, PF ~1.3; Mon–Wed were a consistent drag).
# False = trade all days (weaker, ~PF 1.06). The filter periods and ATR exit multipliers
# are fixed in the strategy (tuned together — not exposed as knobs). DEMO / forward-test.
SIGNAL_FORGE_THU_FRI_ONLY = True


# --- Elder Ratchet Ride (flip + lock) ----------------------------------------------
# Strategy 'elder_ratchet' only. Always-in Elder SafeZone AUTO flip (M5) + a ratchet-lock
# exit. ELDER_K = flip sensitivity (× avg adverse penetration; 3.0 = the validated value;
# lower flips more / whipsaws, higher flips less). ELDER_LEN = penetration lookback (bars).
# ELDER_ARM = ride untrailed until this × ATR14 in profit, then ELDER_GIVE = lock this ×
# ATR14 behind the peak (arm 3.0 / give 1.5 = validated). Promising but UNPROVEN
# (recency-leaning); DEMO / forward-test only, do NOT scale lots.
ELDER_K    = 3.0
ELDER_LEN  = 20
ELDER_ARM  = 3.0
ELDER_GIVE = 1.5
# ELDER_INTRABAR: False (default) = flip only when an M5 bar CLOSES through the trail
# (confirmed, non-repainting). True = flip the moment the LIVE price crosses the trail
# (earlier entry at a better price; the trail level is still a stable completed-bar value,
# so it is NOT a repainting signal — runs on the ~1s engine loop). Backtest (per-tick) showed
# intrabar a bit better (4/4 vs 3/4 quarters, lower DD) but the live 1s loop may narrow it.
# ELDER_THU_FRI_ONLY: False (default) = trade all days. True = only ENTER on Thu & Fri (UTC).
ELDER_INTRABAR      = False
ELDER_THU_FRI_ONLY  = False
# --- Elder ENTRY FILTER (loop-discovered, tick-validated 2026-12-22; default OFF) ---
# Adds a quality gate on the raw Elder flip. All OFF below = base strategy unchanged.
#   ELDER_HTF_FILTER : require M15 close>EMA20(M15) AND H1 close>EMA20(H1) to agree with the flip.
#   ELDER_SLOPE_MIN  : require (M5 close − close[20])/ATR14 ≥ +x for longs / ≤ −x for shorts (0 = off).
#   ELDER_SESS_START/END : only ENTER inside [start, end) UTC hours; -1 = all hours.
# VALIDATED PRESET (49.4M-tick replay Jul–Dec 2026): HTF True + SLOPE_MIN 0.10 + SESS 6→18 =
#   PF 1.41 (IS 1.35 / OOS 1.55), net +$392, maxDD −$128 / 231 trades, vs unfiltered 1.01 / −$533.
#   To enable, set: ELDER_HTF_FILTER=True, ELDER_SLOPE_MIN=0.10, ELDER_SESS_START=6, ELDER_SESS_END=18.
#   DEMO / forward-test ONLY — one window, baseline decayed; do NOT scale lots.
ELDER_HTF_FILTER    = False
ELDER_SLOPE_MIN     = 0.0
ELDER_SESS_START    = -1
ELDER_SESS_END      = -1


# --- AI Channels Clustering (flip) -------------------------------------------------
# Strategy 'ai_channels' only. Always-in trend flip on the LuxAlgo "AI Channels
# (Clustering)" trend state: rolling K-means over the last AICHAN_LEN closes; BUY when an
# M5 bar closes above the top cluster centroid, SELL below the bottom, reverse on the
# opposite flip. AICHAN_LEN = clustering window (30 = validated; bigger = longer-term
# trends). AICHAN_K = number of clusters (5 = validated; more pushes the edges further from
# price so flips are rarer). NO lock / profit cap / window (those all FAILED out of sample).
# A real but THIN edge (PF ~1.09 on 3-month OOS, drawdown > profit); DEMO / forward-test
# only, do NOT scale lots.
AICHAN_LEN = 30
AICHAN_K   = 5
# Optional NRTR-style trailing-stop EXIT for AI Channels (default OFF). When ON, the ride also
# exits if price crosses a ratcheting ATR trail (chandelier: running-extreme −/+ ATR14×MULT),
# in addition to the channel flip. 120d real-tick: ~halves drawdown; gives this stop-less strategy
# a stop. (RWI chop filter alone was slightly better on net; this is partly redundant with it.)
AICHAN_NRTR      = False   # AI Channels trailing-stop exit: True = on, False = off
AICHAN_NRTR_MULT = 3.5     # trail distance = this × ATR14 at entry (wider = more room, fewer stops)


# --- Chop filter (OPTIONAL per-strategy trend-quality entry gate; default OFF) ------
# A simple ON/OFF per-strategy switch. When ON, a NEW ENTRY is only taken while the LuxAlgo
# trend-quality gauge (measured on completed M5 bars) says the market is trending, so the
# strategy sits out chop. Each strategy uses the ONE gauge that helped it in 120d real-tick
# research (hard-wired, not a choice — less confusion):
#   AI Channels -> RWI (Random Walk Index >= CHOP_RWI_MIN): keeps ~94% of profit, ~halves drawdown, fixes the Oct chop
#   Elder       -> RWI: risk-adjusted — PF up, drawdown ~halved (costs ~23% of profit)
#   Mamba       -> TQC (Trend-quality Composite >= CHOP_TQC_MIN): turned a net loser positive
#   EMA Pullback SLOW -> RWI: single-leg test flipped it -$55/PF0.97 -> +$82/PF1.06, both halves +
#       (the +edge only showed at max_trades=1 — set Basket legs = 1 to match it)
# EXITS are NEVER gated. The already-filtered strategies (ST-AI v3/v2, Signal Forge) and the FAST
# EMA-pullback (no benefit) are not wired (the gate HURT or didn't help). See strategies/chop_filter.py.
CHOP_AICHAN        = False  # AI Channels Clustering chop filter (RWI): True = on, False = off
CHOP_ELDER         = False  # Elder Ratchet Ride chop filter (RWI):     True = on, False = off
CHOP_MAMBA         = False  # Mamba 1-min Breakout chop filter (TQC):   True = on, False = off
CHOP_PULLBACK_SLOW = False  # EMA Pullback SLOW chop filter (RWI; +edge only at max_trades=1): on/off
CHOP_RWI_MIN       = 1.0    # RWI trend threshold (indicator default 1.0; higher = stricter)
CHOP_TQC_MIN       = 55.0   # Trend-quality Composite min score, 0-100 (55 = validated for gold M5)


# ─── Breakout Probability (Zeiierman) — a SHARED tool/indicator, not a strategy ───
# Historical conditional odds: given the last candle's colour, how often the NEXT candle's HIGH
# reaches prev_high + i·PERC% and its LOW reaches prev_low - i·PERC%, for levels i=0..LEVELS-1.
# Any strategy can read it via self._breakout_prob(ctx); the engine also stashes it for the dashboard.
BRKPROB_ENABLED  = True        # compute + show the Breakout-Probability panel on the dashboard
BRKPROB_TF       = "M5"        # timeframe of the candles it measures (default matches the chart)
BRKPROB_PERC     = 1.0         # % step per level (1.0 = the original; gold M5 ~0.1 for finer levels)
BRKPROB_LEVELS   = 5           # number of up/down levels (1-5, like the indicator)
BRKPROB_LOOKBACK = 5000        # bars accumulated over = the Pine's max_bars_back (match the chart)


# ─── DI + Breakout Scalper (brkscalp) — strategy-specific knobs ───
# Trades the DI lines (live-bar) + the probability meter; many independent 0.01 legs, each +$TP net.
BRKSCALP_TP          = 0.50    # per-leg net profit to bank ($); each leg closes independently at this
BRKSCALP_LOSS_MODE   = "flip"  # loss handling: "off" (no stop) | "stop" (per-leg $) | "flip" (close on reverse)
BRKSCALP_STOP        = -1.0    # per-leg hard stop ($, NEGATIVE) — only used when LOSS_MODE = "stop"
BRKSCALP_DI_PERIOD   = 14      # DMI DI+/DI- period (14 matches the charted indicator)
BRKSCALP_SLOPE_BARS  = 2       # bars used to judge the top DI line "rising vs turning down"
BRKSCALP_CONVERGE_GAP= 8.0     # |DI+ - DI-| below which the lines count as "converging"
BRKSCALP_PROB_MIN    = 60.0    # probability-meter gate: the matching side must be >= this % (else no trade)
BRKSCALP_PROB_PERC   = 1.0     # % step for the probability meter on the strategy timeframe
# ─── Trend Pullback (trend_pullback) — single-entry EMA-cross + pullback knobs ───
# Validated EURUSD candidate: M3, ADX>=25, 15-pip stop, 1:2. Set SYMBOL=EURUSD + TPB_PIP=0.0001.
TPB_TF        = "M3"     # timeframe for the EMA cross + pullback (M1/M3/M5/M15); M3 = the validated one
TPB_EMA_FAST  = 20      # fast EMA (the pullback line price must touch)
TPB_EMA_SLOW  = 50      # slow EMA (the cross vs the fast one arms the direction)
TPB_WINDOW    = 30      # candles after a cross to wait for the pullback touch (then no trade this cross)
TPB_STOP_PIPS = 15.0    # stop distance in PIPS (15 = validated on EURUSD)
TPB_PIP       = 0.0001  # price per pip for the symbol: EURUSD 0.0001, gold 0.10 (so stop = PIPS*PIP)
TPB_RR        = 2.0     # reward:risk — target = stop * RR (2.0 = 1:2, the validated ratio)
TPB_USE_ADX   = True    # require ADX(14) >= TPB_ADX_MIN at entry (the trend-strength filter that passed WF)
TPB_ADX_MIN   = 25.0    # ADX threshold when TPB_USE_ADX
TPB_HOUR_LO   = 0       # session window START hour (UTC). 0/24 = all hours. 8am-2pm PKT = 3..9
TPB_HOUR_HI   = 24      # session window END hour (UTC, exclusive)

BRKSCALP_BE_ARM      = 1.0     # break-even basket exit: once combined P&L (banked + floating) has
                               #   PEAKED at >= this ($), arm a trail-to-break-even on the WHOLE basket.
                               #   Then if it falls back to <= BE_LEVEL, close ALL legs — escapes the
                               #   range/hedge trap at ~scratch instead of giving the cushion back.
                               #   0 = OFF (no break-even exit).
BRKSCALP_BE_LEVEL    = 0.0     # once armed, close all legs when combined P&L <= this ($). 0 = exact
                               #   break-even; +0.20 locks a touch; a small negative gives the swing room.
BRKSCALP_ADD_GATE    = 0.10    # profit-gated fill ($): a NEW leg in a direction waits until the most
                               #   recent leg already open IN THAT DIRECTION is in profit >= this. Opens
                               #   one, waits for it to go green, then the next — so a stalling move does
                               #   NOT stack the whole basket (fewer legs stuck on a reversal). A fresh
                               #   direction (after a bidir flip) opens at once so it keeps scalping.
                               #   0 = wait for breakeven+. NEGATIVE (e.g. -1) = OFF (fill one-per-tick).
BRKSCALP_BIDIR       = False   # bidirectional fill: False = all legs share one direction (on a mid-fill
                               #   flip it stops adding); True = EACH leg opens in the live direction at
                               #   that tick, so the basket can hold BUY + SELL legs together (needs a
                               #   HEDGING account — this demo is one). Overrides the "flip" loss mode.
# N (max concurrent legs) comes from the global "Basket legs" knob (BASKET_BURST); 0 -> default 5.


# ─── Martingale Grid (news) — strategy-specific knobs ───
# Only the "martingale_grid" strategy reads these; every other strategy ignores them.
#
# LOT PROGRESSION. How each deeper leg is sized (base = LOT above, the first leg):
#   "x2"     geometric ×2   -> 0.01, 0.02, 0.04, 0.08, 0.16, 0.32  (video-exact; max risk)
#   "x1.5"   geometric ×1.5 -> 0.01, 0.02, 0.03, 0.04, 0.06, 0.09  (floored monotonic)
#   "linear" additive +base -> 0.01, 0.02, 0.03, 0.04, 0.05, 0.06  (mildest)
MG_PROGRESSION = "x2"
# GRID STEP ($). Add the next (bigger) leg each time price moves this far AGAINST the
# open basket, measured from the worst (deepest) entry.
MG_GRID_STEP = 1.0
# MAX LEGS. Hard cap on legs in a basket — the only automatic brake when the stop is OFF.
MG_MAX_LEGS = 6
# SCALED TAKE-PROFIT. $ you'd bank on a lone 0.01 leg; the live target is
#   MG_BASE_PROFIT × (total_lots / LOT) , so it grows with the whole stack (legs AND lots).
MG_BASE_PROFIT = 1.0
# OPTIONAL hard basket stop ($, ≤ 0). 0 = OFF (default). With it OFF a one-way move has
# NO auto-exit — at ×2/6 legs that is 0.63 lots (a $10 adverse move = −$630 floating).
MG_BASKET_STOP = 0.0
# OPTIONAL DI chop filter (default OFF). ON = only open a new basket while the DMI DI
# lines are TANGLED (|DI+ - DI-| < MG_DI_THRESH = ranging), since the martingale only
# survives in chop. (Backtested as trades-less-not-more-profitable; a knob to explore.)
MG_DI_FILTER = False
MG_DI_THRESH = 12.0


# ─── Escalating Basket (compounding) — strategy-specific knobs ───
# Only the "escalating_basket" strategy reads these. A basket is a BURST of equal legs;
# after each WIN the next basket grows (more legs + bigger lot); a loss resets to base.
#   legs = EB_BASE_LEGS + EB_LEG_STEP × level   (capped at EB_MAX_LEGS)
#   lot  = LOT × EB_LOT_MULT ^ level            (capped at EB_MAX_LOT)
EB_BASE_LEGS = 3           # legs in the first basket (all the same lot)
EB_LEG_STEP = 1            # extra legs added per WIN
EB_LOT_MULT = 2.0          # lot multiplier per WIN (×2 = double each win)
EB_BASE_PROFIT = 1.0       # scaled TP $/0.01-unit (closes on a ~$1 favorable move)
EB_MAX_LEGS = 12           # hard cap on legs after a long win streak
EB_MAX_LOT = 1.0           # hard cap on the per-leg lot
EB_BASKET_STOP = 0.0       # optional hard $ stop (≤0; 0 = OFF). Needed for a loss to
                           # register (and thus for the reset-on-loss to ever fire).
EB_RESET_ON_LOSS = True    # True = drop back to Basket 1 after a losing basket
# ---- DI Trend Scalp (DMI) — basket scalper trend-set by the DMI DI lines ----
DISCALP_TF        = "M5"    # timeframe for the DI/ADX trend signal
DISCALP_DI_PERIOD = 14      # DMI DI-line / ADX period
DISCALP_ADX_MIN   = 20.0    # only trade when ADX > this (trending, not chop)
DISCALP_SLOPE_BARS = 3      # bars over which the DI gap slope ("which line is rising") is measured

# ---- DI Live Cross (DMI) — chart-faithful: side = which DI line is on top, read on
#      the LIVE forming bar; flips on the RAW line cross (no lag, no slope). --------
DISCROSS_TF        = "M5"    # timeframe for the DI lines (M1/M5/M15 — the supported set)
DISCROSS_DI_PERIOD = 14      # DMI DI-line period (14 matches the charted indicator)
DISCROSS_USE_ADX   = False   # optional: only OPEN a basket when ADX > DISCROSS_ADX_MIN (default OFF)
DISCROSS_ADX_MIN   = 20.0    # ADX gate for OPENS only, used when DISCROSS_USE_ADX is on
DISCROSS_TURN_FLIP = True    # also flip when the LEADING (on-top) DI line turns against the basket
                             #   (red on top stops rising & starts falling -> flip to BUY, before any cross)
DISCROSS_TURN_BARS = 2       # bars over which the leading line's OWN slope (rising/falling) is measured
DISCROSS_CONFIRM_CONVERGE = False  # on a turn-flip, ALSO require the OTHER (bottom) line to turn TOWARD
                                   #   the leader (converging) before flipping — red turns down AND green
                                   #   turns up -> flip; green merely dips while red keeps falling -> hold
DISCROSS_CAUTION_TRIM = False # DE-RISK an UNCONFIRMED turn: when the leading (on-top) line rolls over
                              #   AGAINST the open basket but the other line is NOT yet converging (same
                              #   state that HOLDS under converge), cap the basket to DISCROSS_CAUTION_LEGS
                              #   legs — stop stacking more size into a possibly-building reversal. It does
                              #   not close existing legs (engine closes whole baskets); it freezes growth.
DISCROSS_CAUTION_LEGS = 2    # max legs to allow while in that caution window (1..max_trades)
DISCROSS_FLAT_ON_TURN = False # MOMENTUM GATE (alt to flip): only hold a basket while the DOMINANT DI
                              #   line is RISING. When the leading line turns DOWN, CLOSE and go FLAT —
                              #   do NOT flip to the other side. Stay flat (no new baskets) until a DI
                              #   line is rising again, then trade THAT side (green rising=BUY, red=SELL).
                              #   ON overrides turn-flip/converge/cooldown. The idea: sit out the choppy
                              #   turning zones instead of flip-flopping through them.
DISCROSS_REOPEN_COOLDOWN = 0 # DE-CHURN: seconds to WAIT after ANY basket closes (target/flip/flat/stop)
                             #   before opening a NEW basket. 0 = reopen immediately (default). Attacks the
                             #   open->+$2 target->instant-reopen cycle that generates most of the churn.
DISCROSS_FLIP_COOLDOWN = 0   # DE-WHIPSAW: seconds the OPPOSITE (flip) signal must hold CONTINUOUSLY
                             #   on the live forming bar before the basket actually flips. 0 = off
                             #   (flip the instant it appears — pure repaint, whipsaws). A wiggle that
                             #   reverts before N sec resets the timer, so only a sustained turn flips.
                             #   While a flip is pending the basket FREEZES (no new legs; target/stop
                             #   still exit). Only bites on the live 1-sec loop; on M5 bars it's coarse.

# ---- DI Live Cross FLAT (DMI) : dedicated momentum-gate strategy (di_cross_flat) ----
#   The FLAT-mode variant promoted to its own strategy (best DMI config in tick-replay):
#   only HOLD a basket while the DOMINANT DI line is RISING; on a turn, CLOSE to flat (no
#   flip) and wait for a line to rise again. Pair with the engine's DAILY_PROFIT_TARGET +
#   DAILY_LOSS_LIMIT to bound the day. Own knobs so it never clashes with DI Live Cross.
DIFLAT_TF          = "M15"   # DMI timeframe (M1/M5/M15); M15 tested best (least whipsaw)
DIFLAT_DI_PERIOD   = 14      # DMI DI-line period (14 = charted indicator)
DIFLAT_TURN_BARS   = 2       # candles over which the dominant line's own slope is measured (sensitivity)
DIFLAT_REOPEN_COOLDOWN = 0   # seconds to wait after a basket closes before opening the next (0 = off)
DIFLAT_USE_ADX     = False   # optional: only OPEN a basket while ADX > DIFLAT_ADX_MIN (default off)
DIFLAT_ADX_MIN     = 20.0    # ADX gate for OPENS only, when DIFLAT_USE_ADX is on
DIFLAT_MAX_PER_RUN = 1       # max BASKETS per rising-momentum run (per flat leg). 1 = take one basket
                             #   per rising phase then stay flat until the line turns and a NEW rise
                             #   starts (best in testing); 2 = allow two; 0 = unlimited. A basket still
                             #   stacks its own legs (3-6); this caps the NUMBER of baskets, not legs.

# ---- DI Live Cross Recovery: morning session window, in PAKISTAN time (PKT = UTC+5) ----
#   The RISK control for the hedge-recovery. Only OPEN baskets inside the window, and
#   FORCE-FLAT (close everything, win or lose) once DIREC_FLAT_HOUR arrives so nothing is
#   carried into the risky afternoon/news. Tested best 8am->2pm PKT (bounds the drawdown).
DIREC_START_HOUR = 8         # PKT hour to START opening baskets (0-23). 8 = 8am PKT.
DIREC_FLAT_HOUR  = 14        # PKT hour to FORCE-FLAT and stop for the day (1-24). 14 = 2pm PKT; 24 = never.

# ---- Mamba 1-min Breakout (mamba_breakout only) ----
#   5m trend bias + 1m prior-K breakout entry, tight ATR stop, selectable exit.
#   Mechanized retail scalper; tick-replay = breakeven ceiling (PF ~1.0-1.05). Demo only.
MAMBA_EXIT_MODE = "both"     # 'rr' = RR target only, 'ride' = opposite-breakout only,
                             # 'both' = whichever comes first (RR target OR opposite breakout).
MAMBA_RR        = 4.0        # target = this x stop distance (used in 'rr' and 'both').
MAMBA_K         = 15         # 1m breakout lookback (bars): close must clear the prior-K high/low.
MAMBA_STOP_ATR  = 1.5        # tight stop = this x ATR(14) on the 1m entry timeframe.
MAMBA_START_HOUR = 8         # PKT hour to START taking entries (0-23). 8 = 8am PKT (London).
MAMBA_FLAT_HOUR  = 14        # PKT hour to FORCE-FLAT and stop (1-24). 14 = 2pm PKT; 0/24 = all hours.
                             # The 8-2pm PKT (London) window lifts PF from ~1.0 (all hours) to ~1.3.

# ---- Grid Hunter (grid_hunter only) — ACCOUNT-KILLER replica, DEMO ONLY ----
#   Dual-direction fixed-lot averaging grid (Gold Hunter V9 / Finance Scalper Bot V1).
#   Input names match the EA. Calibrated from 1,379 of its real live trades.
#   Blows up a small account on the first trend. DEMO ONLY.
GRIDH_LOT_START   = 0.01     # EA: Lot_start.
GRIDH_LOT_MULT    = 1.0      # EA: Lot_multiplier (1.0 = flat; >1 = martingale lot per leg).
GRIDH_TP_PIPS     = 420      # EA: Take_profit_combined_in_pips (combined profit per side to close).
GRIDH_STEP_PIPS   = 1020     # EA: Pip_step_in_pips (adverse move before adding a leg).
GRIDH_MAX_ORDERS  = 10       # EA: Max_orders (per side).
GRIDH_PIP_VALUE   = 0.001    # price per "pip" on this symbol (3-digit XAUUSDm -> 0.001; so
                             # TP 420 = $0.42, step 1020 = $1.02 -> the fast churn seen live).
GRIDH_BASKET_STOP = 0.0      # <0 = cut a side at this $ combined loss (adds a stop); 0 = OFF (raw EA).
GRIDH_START_HOUR  = 0        # PKT session start (0-23); 0 with flat 24 = all hours (raw EA).
GRIDH_FLAT_HOUR   = 24       # PKT force-flat hour (1-24); 24 = never (raw EA).
GRIDH_SPAM        = True     # True = add up to Max_orders/side on EVERY tick (the real EA, decoded
                             # from live trades: opens ~every 280ms). False = add only on a step move.
GRIDH_PER_LEG_TP  = False    # False = close a whole SIDE at a combined target (the real EA: bundles
                             # a winner+small-loser leg -> ~66% win). True = close each leg at its own TP.
# One-DIRECTIONAL side pick. The real EA commits to ONE side and never flips — decoded
# from 3954 live opens over ~24h: 100% SELL, 0 BUY (it sold from the session top as price
# broke DOWN, then spammed that one side). AUTO reproduces that: pick the side by a
# PREVIOUS SWING HIGH/LOW breakout, confirmed by an EMA trend filter; or force a side.
GRIDH_DIR_MODE      = "auto"  # "auto" | "buy" | "sell". AUTO = swing-breakout + EMA (the decoded behavior).
GRIDH_SIGNAL_TF     = "M5"    # timeframe for the swing high/low + EMA that pick the side.
GRIDH_EMA_PERIOD    = 50      # EMA trend filter: commit BUY only while price > EMA, SELL only while < EMA.
GRIDH_SWING_STRENGTH = 2      # fractal strength = bars on EACH side that define a swing high/low.

# ---- MA200 Retest (trend) — validated positive-skew trend-continuation ----
#   Regime (price vs SMA) + pullback retest + confirmation candle + DMI DI-gap
#   conviction; ONE position, 1.5xATR-capped stop, ride to the MA flip (no TP).
MA200R_TF          = "M15"  # timeframe for ALL signals (M5 / M15 / M30 / H1)
MA200R_MA_PERIOD   = 200    # SMA period for the trend regime
MA200R_RETEST_LOOK = 5      # bars the pullback is measured over
MA200R_RETEST_ATR  = 0.5    # retest = price came within this x ATR of the MA
MA200R_STOP_ATR    = 1.5    # initial stop cap = entry - this x ATR (1.5 = the floor)
MA200R_ATR_PERIOD  = 14     # ATR period (stop sizing + retest distance)
MA200R_DI_PERIOD   = 14     # DMI DI-line period
MA200R_DI_GAP      = True   # require DI agreement + widening gap (conviction filter)

EB_GUARD_MOVE = 15.0       # BALANCE GATE: before stepping UP a level, the account
                           # balance must be able to absorb a $EB_GUARD_MOVE adverse
                           # price move at the NEXT level's size (total_lots × $100 ×
                           # EB_GUARD_MOVE). If not, the level is HELD until the balance
                           # (grown by banked wins) can carry it. 0 = gate OFF (always
                           # advance on a win, the old behaviour). Only gates stepping UP.


# ─────────────────────────────────────────────────────────────────────────────
# EXECUTION / HOUSEKEEPING
# ─────────────────────────────────────────────────────────────────────────────

LOOP_SECONDS = 1           # how often the main loop runs (seconds) — 1s reduces stop overshoot on fast moves
# OPTIONAL near-tick loop: OFF by default (nothing changes). When ON, the main loop polls much faster
# (FAST_LOOP_SECONDS) so exits/opens react closer to per-tick — useful for M1 scalping. Isolated: it
# only shortens the loop sleep; no strategy logic changes. Turn on only for a fast-scalp strategy.
FAST_LOOP_ENABLED = False   # True = run the loop at FAST_LOOP_SECONDS instead of LOOP_SECONDS
FAST_LOOP_SECONDS = 0.1     # loop interval when FAST_LOOP_ENABLED (0.02-1.0; ~per-tick polling)
NEW_BASKET_DELAY_SEC = 2   # wait this many seconds after a basket closes before opening a NEW basket (0 = off; manual orders ignore it)

# MARKET-CLOSED guard (weekends / holidays / feed outages). When the market is
# closed the terminal keeps returning the LAST tick (not None) — it just stops
# changing — so the bot would otherwise fire a rejected order every loop
# (retcode 10018). If the live quote does not change for MARKET_STALE_SECONDS,
# treat the market as CLOSED and attempt NO orders (none could fill). Also, after
# a broker "market closed" rejection, pause new orders for MARKET_CLOSED_BACKOFF_SECONDS.
# Both resume automatically the moment quotes start flowing again. Set either to 0 to disable.
MARKET_STALE_SECONDS = 120          # quote frozen this long -> market closed (0 = off)
MARKET_CLOSED_BACKOFF_SECONDS = 60  # pause after a 10018 rejection (0 = off)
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
DASHBOARD_HOST = "0.0.0.0"
DASHBOARD_PORT = 5000

# Blank = no login (fine for local/RDP use). Set a shared password to require a
# login on EVERY page/route — do this whenever DASHBOARD_HOST is not 127.0.0.1.
DASHBOARD_PASSWORD = "895843fF4"


# ─────────────────────────────────────────────────────────────────────────────
# RUNTIME SETTINGS  (edited from the dashboard Config tab; persisted to
# data/settings.json, which OVERRIDES the defaults above at startup)
# ─────────────────────────────────────────────────────────────────────────────
#
# The values above are the defaults. Anything saved from the dashboard is stored
# in data/settings.json and re-applied here every time the bot starts, so you do
# NOT have to hand-edit this file on the server any more. settings.json is
# git-ignored, so pulling new code never overwrites your live settings.

import os as _os
import json as _json

# ─────────────────────────────────────────────────────────────────────────────
# MULTI-INSTANCE SUPPORT
# Run several bots (one per MT5 terminal / account) on one machine. Each instance
# is launched with env vars (see run_instances.py). When BOT_INSTANCE is unset
# everything below falls back to the original single-instance behaviour, so any
# existing setup is unchanged.
#   BOT_INSTANCE      a short name, e.g. "acc1" -> data/acc1/ holds its state
#   BOT_TERMINAL_PATH full path to that account's terminal64.exe ("" = attach to
#                     whatever terminal is already running — single-instance)
#   BOT_PORT          dashboard port for this instance (default DASHBOARD_PORT)
#   BOT_HOST          dashboard bind host (default DASHBOARD_HOST)
#   BOT_MAGIC         override the MAGIC id (optional; accounts differ anyway)
# ─────────────────────────────────────────────────────────────────────────────
INSTANCE = _os.environ.get("BOT_INSTANCE", "").strip()
TERMINAL_PATH = _os.environ.get("BOT_TERMINAL_PATH", "").strip()
# Port for the fleet OVERVIEW page (overview.py) that aggregates + controls all
# instances. Separate from the per-instance dashboard ports.
OVERVIEW_PORT = int(_os.environ.get("BOT_OVERVIEW_PORT", "4999"))
if _os.environ.get("BOT_PORT"):
    DASHBOARD_PORT = int(_os.environ["BOT_PORT"])
if _os.environ.get("BOT_HOST"):
    DASHBOARD_HOST = _os.environ["BOT_HOST"].strip()
if _os.environ.get("BOT_MAGIC"):
    MAGIC = int(_os.environ["BOT_MAGIC"])

# Per-instance data dir (settings/trades/backups) so instances never clobber
# each other. No BOT_INSTANCE -> the original data/ folder.
_BASE_DATA = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "data")
DATA_DIR = _os.path.join(_BASE_DATA, INSTANCE) if INSTANCE else _BASE_DATA
_SETTINGS_FILE = _os.path.join(DATA_DIR, "settings.json")

# key -> (caster, validator, needs_engine_restart)
# needs_engine_restart: STRATEGY/SYMBOL only take effect on the next engine
# (re)start; the rest are read live each loop and apply immediately.
# Pared down to the controls that matter day to day (dashboard Config tab +
# overview fleet controls). The basket STOP is set via the dedicated basket-stop
# control (modes: fixed-$ / price-level / off), not here. Other tunables
# (GRID_STEP, MAX_TRADES, PROFIT_TARGET, the MA/EMA periods, REENTRY_PULLBACK,
# TRAIL_START/TRAIL_GIVEBACK, NEW_BASKET_DELAY_SEC, LOT_STEP) stay as code defaults
# above and are no longer exposed in the UI.
_EDITABLE = {
    "STRATEGY":               (str,   lambda v: bool(v.strip()),          True),
    "SYMBOL":                 (str,   lambda v: bool(v.strip()),          True),
    "TIMEFRAME":              (str,   lambda v: v in ("M1", "M5", "M15"), True),
    "LOT":                    (float, lambda v: 0 < v <= 100,             False),
    # Trailing profit (basket scalps). ENABLED gates the rest in the UI.
    "BASKET_TRAIL_ENABLED":   (bool,  lambda v: True,                     False),
    "BASKET_TRAIL_ARM":       (float, lambda v: 0 < v <= 100,             False),
    "BASKET_TRAIL_GIVEBACK":  (float, lambda v: 0 < v <= 100,             False),
    "BASKET_TRAIL_FLOOR":     (float, lambda v: 0 <= v <= 100,            False),
    # Daily P&L gate (per instance, applied live). 0 = OFF for either.
    "DAILY_PROFIT_TARGET":    (float, lambda v: v >= 0,                   False),
    "DAILY_LOSS_LIMIT":       (float, lambda v: v <= 0,                   False),
    # Range-scalp v2 leg count (how many 0.01 legs a basket bursts/caps at).
    "RANGE_BURST":            (int,   lambda v: 1 <= v <= 12,             False),
    # Universal basket burst (legs opened AT ONCE on entry) for ALL strategies.
    # 0 = each strategy's own default; 1..10 = force that many (capped at max_trades).
    "BASKET_BURST":           (int,   lambda v: 0 <= v <= 10,             False),
    # Universal basket profit target ($) for ALL strategies. 0 = strategy default.
    "BASKET_PROFIT_TARGET":   (float, lambda v: 0 <= v <= 1000,          False),
    # Universal basket STOP-LOSS ($, NEGATIVE) for ALL strategies. 0 = OFF (stop-control
    # mode governs); < 0 = force that hard $ basket stop, overriding the mode.
    "BASKET_STOP_LOSS":       (float, lambda v: -100000 <= v <= 0,       False),
    # Recent-range scalp leg count (grid_recent_range_scalp only).
    "RECENT_RANGE_BURST":     (int,   lambda v: 1 <= v <= 12,             False),
    # Trend Rider stop ($, NEGATIVE). The bounded loss at which the single position
    # is cut. Only trend_rider reads it.
    "TREND_RIDER_STOP":       (float, lambda v: -1000 <= v < 0,          False),
    # ADX trend-strength entry filter — fleet-wide ON/OFF (per-strategy adx_min in code).
    "ADX_FILTER_ENABLED":     (bool,  lambda v: True,                     False),
    # SuperTrend AI only: trend-flip exit ON/OFF, and the strength-selector (0 = all).
    "STAI_FLIP_EXIT":         (bool,  lambda v: True,                     False),
    "STAI_STRENGTH_MIN":      (int,   lambda v: 0 <= v <= 10,             False),
    "STAIV2_SIGNAL_MODE":     (str,   lambda v: v in ("close","intrabar"), False),
    "STAIV2_STRUCTURE":       (str,   lambda v: v in ("single","basket"), False),
    "STAIV2_REQUIRE_STEP":    (bool,  lambda v: True,                     False),
    "STAIV2_DI_FILTER":       (bool,  lambda v: True,                     False),
    "STAIV2_DI_TF":           (str,   lambda v: v in ("M1","M5","M15","M30","H1"), False),
    "STAIV2_DI_PERIOD":       (int,   lambda v: 2 <= v <= 100,            False),
    "STAIV2_MAX_LEGS":        (int,   lambda v: 1 <= v <= 20,             False),
    "STAIV2_FLAT_REVERSION":  (str,   lambda v: v in ("off","converge","cross"), False),
    "STAIV2_DI_CONVERGE_GAP": (float, lambda v: 0.1 <= v <= 100,          False),
    "STAIV2_START_HOUR":      (int,   lambda v: 0 <= v <= 23,             False),
    "STAIV2_FLAT_HOUR":       (int,   lambda v: 1 <= v <= 24,             False),
    "STAIV3_STR_MIN":         (int,   lambda v: 0 <= v <= 10,             False),
    "STAIV3_ARM":             (float, lambda v: 0 <= v <= 1000,           False),
    "STAIV3_GIVEBACK":        (float, lambda v: 0 <= v <= 1000,           False),
    "STAIV3_LOCK_FROM_ENTRY": (bool,  lambda v: True,                     False),
    "STAIV3_HARD_STOP":       (float, lambda v: -1000 <= v <= 0,          False),
    "STAIV3_TIER3_ENABLED":   (bool,  lambda v: True,                     False),
    "STAIV3_TIER3_STR_MIN":   (int,   lambda v: 0 <= v <= 10,             False),
    "STAIV3_TIER3_ARM":       (float, lambda v: 0 <= v <= 1000,           False),
    "STAIV3_TIER3_GIVEBACK":  (float, lambda v: 0 <= v <= 1000,           False),
    # Signal Forge: day-of-week entry filter (True = Thu/Fri only; signal_forge only).
    "SIGNAL_FORGE_THU_FRI_ONLY": (bool, lambda v: True,                   False),
    # Elder Ratchet Ride: flip sensitivity (k) / penetration lookback / ratchet arm+give (elder_ratchet only).
    "ELDER_K":                (float, lambda v: 0.1 <= v <= 10,           False),
    "ELDER_LEN":              (int,   lambda v: 2 <= v <= 250,            False),
    "ELDER_ARM":              (float, lambda v: 0.1 <= v <= 20,           False),
    "ELDER_GIVE":             (float, lambda v: 0.1 <= v <= 20,           False),
    "ELDER_INTRABAR":         (bool,  lambda v: True,                     False),
    "ELDER_THU_FRI_ONLY":     (bool,  lambda v: True,                     False),
    # Elder entry filter (loop-validated preset, default off; elder_ratchet only).
    "ELDER_HTF_FILTER":       (bool,  lambda v: True,                     False),
    "ELDER_SLOPE_MIN":        (float, lambda v: 0 <= v <= 5,              False),
    "ELDER_SESS_START":       (int,   lambda v: -1 <= v <= 24,            False),
    "ELDER_SESS_END":         (int,   lambda v: -1 <= v <= 24,            False),
    # AI Channels Clustering: K-means window + cluster count (ai_channels only).
    "AICHAN_LEN":             (int,   lambda v: 5 <= v <= 250,            False),
    "AICHAN_K":               (int,   lambda v: 3 <= v <= 10,             False),
    "AICHAN_NRTR":            (bool,  lambda v: True,                     False),
    "AICHAN_NRTR_MULT":       (float, lambda v: 0.5 <= v <= 10.0,         False),
    # Chop filter: optional per-strategy trend-quality entry gate ON/OFF + shared thresholds.
    "CHOP_AICHAN":            (bool,  lambda v: True,                     False),
    "CHOP_ELDER":             (bool,  lambda v: True,                     False),
    "CHOP_MAMBA":             (bool,  lambda v: True,                     False),
    "CHOP_PULLBACK_SLOW":     (bool,  lambda v: True,                     False),
    "CHOP_RWI_MIN":           (float, lambda v: 0.1 <= v <= 5.0,          False),
    "CHOP_TQC_MIN":           (float, lambda v: 0.0 <= v <= 100.0,        False),
    # Breakout Probability (shared tool): on/off + timeframe + % step + levels + history.
    "BRKPROB_ENABLED":        (bool,  lambda v: True,                     False),
    "BRKPROB_TF":             (str,   lambda v: v in ("M1","M5","M15","M30","H1"), False),
    "BRKPROB_PERC":           (float, lambda v: 0.01 <= v <= 10,          False),
    "BRKPROB_LEVELS":         (int,   lambda v: 1 <= v <= 5,              False),
    "BRKPROB_LOOKBACK":       (int,   lambda v: 50 <= v <= 20000,         False),
    # DI + Breakout Scalper: per-leg TP / loss mode / stop / DI period / slope / converge / prob gate.
    "BRKSCALP_TP":            (float, lambda v: 0.05 <= v <= 50,          False),
    "BRKSCALP_LOSS_MODE":     (str,   lambda v: v in ("off","stop","flip"), False),
    "BRKSCALP_STOP":          (float, lambda v: -100000 <= v < 0,         False),
    "BRKSCALP_DI_PERIOD":     (int,   lambda v: 2 <= v <= 100,            False),
    "BRKSCALP_SLOPE_BARS":    (int,   lambda v: 1 <= v <= 20,             False),
    "BRKSCALP_CONVERGE_GAP":  (float, lambda v: 0.1 <= v <= 100,          False),
    "BRKSCALP_PROB_MIN":      (float, lambda v: 0 <= v <= 100,            False),
    "BRKSCALP_PROB_PERC":     (float, lambda v: 0.01 <= v <= 10,          False),
    "TPB_TF":                 (str,   lambda v: v in ("M1","M3","M5","M15"), True),
    "TPB_EMA_FAST":           (int,   lambda v: 2 <= v <= 200,            False),
    "TPB_EMA_SLOW":           (int,   lambda v: 3 <= v <= 400,            False),
    "TPB_WINDOW":             (int,   lambda v: 1 <= v <= 300,            False),
    "TPB_STOP_PIPS":          (float, lambda v: 0.1 <= v <= 100000,       False),
    "TPB_PIP":                (float, lambda v: 0.00001 <= v <= 100,      False),
    "TPB_RR":                 (float, lambda v: 0.2 <= v <= 20,           False),
    "TPB_USE_ADX":            (bool,  lambda v: True,                     False),
    "TPB_ADX_MIN":            (float, lambda v: 0 <= v <= 100,            False),
    "TPB_HOUR_LO":            (int,   lambda v: 0 <= v <= 24,             False),
    "TPB_HOUR_HI":            (int,   lambda v: 0 <= v <= 24,             False),
    "BRKSCALP_BE_ARM":        (float, lambda v: 0 <= v <= 1000,           False),
    "BRKSCALP_BE_LEVEL":      (float, lambda v: -1000 <= v <= 1000,       False),
    "BRKSCALP_ADD_GATE":      (float, lambda v: -100 <= v <= 50,          False),
    "BRKSCALP_BIDIR":         (bool,  lambda v: True,                     False),
    # Optional near-tick loop (global; OFF by default).
    "FAST_LOOP_ENABLED":      (bool,  lambda v: True,                     False),
    "FAST_LOOP_SECONDS":      (float, lambda v: 0.02 <= v <= 1.0,         False),
    # Martingale Grid only: progression / grid step / leg cap / scaled-TP base / opt stop.
    "MG_PROGRESSION":         (str,   lambda v: v in ("x2","x1.5","linear"), False),
    "MG_GRID_STEP":           (float, lambda v: 0 < v <= 1000,            False),
    "MG_MAX_LEGS":            (int,   lambda v: 1 <= v <= 20,             False),
    "MG_BASE_PROFIT":         (float, lambda v: 0 < v <= 1000,           False),
    "MG_BASKET_STOP":         (float, lambda v: -100000 <= v <= 0,       False),
    "MG_DI_FILTER":           (bool,  lambda v: True,                     False),
    "MG_DI_THRESH":           (float, lambda v: 0 < v <= 100,            False),
    # Escalating Basket only: burst size / growth per win / caps / scaled-TP base / stop.
    "EB_BASE_LEGS":           (int,   lambda v: 1 <= v <= 12,            False),
    "EB_LEG_STEP":            (int,   lambda v: 0 <= v <= 5,             False),
    "EB_LOT_MULT":            (float, lambda v: 1 <= v <= 5,            False),
    "EB_BASE_PROFIT":         (float, lambda v: 0 < v <= 1000,           False),
    "EB_MAX_LEGS":            (int,   lambda v: 1 <= v <= 40,            False),
    "EB_MAX_LOT":             (float, lambda v: 0.01 <= v <= 100,        False),
    "EB_BASKET_STOP":         (float, lambda v: -100000 <= v <= 0,       False),
    "EB_RESET_ON_LOSS":       (bool,  lambda v: True,                     False),
    "EB_GUARD_MOVE":          (float, lambda v: 0 <= v <= 100000,         False),
    "MA200R_TF":              (str,   lambda v: v in ("M1","M5","M15","M30","H1"), False),
    "MA200R_MA_PERIOD":       (int,   lambda v: 20 <= v <= 500,           False),
    "MA200R_RETEST_LOOK":     (int,   lambda v: 1 <= v <= 30,             False),
    "MA200R_RETEST_ATR":      (float, lambda v: 0 < v <= 5,               False),
    "MA200R_STOP_ATR":        (float, lambda v: 0.2 <= v <= 10,           False),
    "MA200R_ATR_PERIOD":      (int,   lambda v: 2 <= v <= 100,            False),
    "MA200R_DI_PERIOD":       (int,   lambda v: 2 <= v <= 100,            False),
    "MA200R_DI_GAP":          (bool,  lambda v: True,                      False),
    "DISCALP_TF":             (str,   lambda v: v in ("M1","M5","M15","M30","H1"), False),
    "DISCALP_DI_PERIOD":      (int,   lambda v: 2 <= v <= 100,            False),
    "DISCALP_ADX_MIN":        (float, lambda v: 0 <= v <= 100,            False),
    "DISCALP_SLOPE_BARS":     (int,   lambda v: 1 <= v <= 20,             False),
    "DISCROSS_TF":            (str,   lambda v: v in ("M1","M5","M15"),   False),
    "DISCROSS_DI_PERIOD":     (int,   lambda v: 2 <= v <= 100,            False),
    "DISCROSS_USE_ADX":       (bool,  lambda v: True,                     False),
    "DISCROSS_ADX_MIN":       (float, lambda v: 0 <= v <= 100,            False),
    "DISCROSS_TURN_FLIP":     (bool,  lambda v: True,                     False),
    "DISCROSS_TURN_BARS":     (int,   lambda v: 1 <= v <= 20,             False),
    "DISCROSS_CONFIRM_CONVERGE": (bool, lambda v: True,                   False),
    "DISCROSS_CAUTION_TRIM":  (bool,  lambda v: True,                     False),
    "DISCROSS_CAUTION_LEGS":  (int,   lambda v: 1 <= v <= 20,             False),
    "DISCROSS_FLAT_ON_TURN":  (bool,  lambda v: True,                     False),
    "DISCROSS_REOPEN_COOLDOWN": (int, lambda v: 0 <= v <= 3600,           False),
    "DISCROSS_FLIP_COOLDOWN": (int,   lambda v: 0 <= v <= 3600,           False),
    "DIFLAT_TF":              (str,   lambda v: v in ("M1","M5","M15"),   False),
    "DIFLAT_DI_PERIOD":       (int,   lambda v: 2 <= v <= 100,            False),
    "DIFLAT_TURN_BARS":       (int,   lambda v: 1 <= v <= 20,             False),
    "DIFLAT_REOPEN_COOLDOWN": (int,   lambda v: 0 <= v <= 3600,           False),
    "DIFLAT_USE_ADX":         (bool,  lambda v: True,                     False),
    "DIFLAT_ADX_MIN":         (float, lambda v: 0 <= v <= 100,            False),
    "DIFLAT_MAX_PER_RUN":     (int,   lambda v: 0 <= v <= 20,             False),
    "DIREC_START_HOUR":       (int,   lambda v: 0 <= v <= 23,             False),
    "DIREC_FLAT_HOUR":        (int,   lambda v: 1 <= v <= 24,             False),
    "MAMBA_EXIT_MODE":        (str,   lambda v: v in ("rr","ride","both"), False),
    "MAMBA_RR":               (float, lambda v: 0.5 <= v <= 20,           False),
    "MAMBA_K":                (int,   lambda v: 3 <= v <= 60,             False),
    "MAMBA_STOP_ATR":         (float, lambda v: 0.1 <= v <= 10,           False),
    "MAMBA_START_HOUR":       (int,   lambda v: 0 <= v <= 23,             False),
    "MAMBA_FLAT_HOUR":        (int,   lambda v: 1 <= v <= 24,             False),
    "GRIDH_LOT_START":        (float, lambda v: 0.01 <= v <= 100,         False),
    "GRIDH_LOT_MULT":         (float, lambda v: 1.0 <= v <= 10,           False),
    "GRIDH_TP_PIPS":          (float, lambda v: 1 <= v <= 100000,         False),
    "GRIDH_STEP_PIPS":        (float, lambda v: 1 <= v <= 100000,         False),
    "GRIDH_MAX_ORDERS":       (int,   lambda v: 1 <= v <= 500,            False),
    "GRIDH_PIP_VALUE":        (float, lambda v: 0.00001 <= v <= 10,       False),
    "GRIDH_BASKET_STOP":      (float, lambda v: -100000 <= v <= 0,        False),
    "GRIDH_START_HOUR":       (int,   lambda v: 0 <= v <= 23,             False),
    "GRIDH_FLAT_HOUR":        (int,   lambda v: 1 <= v <= 24,             False),
    "GRIDH_SPAM":             (bool,  lambda v: True,                     False),
    "GRIDH_PER_LEG_TP":       (bool,  lambda v: True,                     False),
    "GRIDH_DIR_MODE":         (str,   lambda v: v in ("auto","buy","sell"), False),
    "GRIDH_SIGNAL_TF":        (str,   lambda v: v in ("M1","M5","M15","M30","H1"), False),
    "GRIDH_EMA_PERIOD":       (int,   lambda v: 2 <= v <= 500,            False),
    "GRIDH_SWING_STRENGTH":   (int,   lambda v: 1 <= v <= 10,             False),
    "DRY_RUN":                (bool,  lambda v: True,                     False),
}
# NOTE: DAILY_PROFIT_TARGET / DAILY_LOSS_LIMIT are now UI-editable (per-instance via
# the dashboard, fleet-wide via the overview). DAILY_RESET_HOUR_PKT is deliberately
# NOT editable — it is the day boundary (changing it live would shift the trading-day
# key mid-day), so it stays fleet-wide here in config.py; change it here + restart.


def editable_settings():
    """Current values of the dashboard-editable settings, with metadata."""
    return {k: {"value": globals()[k], "needs_restart": meta[2]}
            for k, meta in _EDITABLE.items()}


def _coerce(key, raw):
    caster, valid, _ = _EDITABLE[key]
    if caster is bool:
        val = raw if isinstance(raw, bool) else str(raw).strip().lower() in (
            "1", "true", "yes", "on")
    else:
        val = caster(raw)
    if not valid(val):
        raise ValueError(f"invalid value for {key!r}: {raw!r}")
    return val


def apply_settings(overrides, persist=True):
    """Validate then apply overrides to this module live. Returns cleaned dict.

    Raises ValueError on any bad value (nothing is applied if validation fails).
    STRATEGY is checked against the registered strategy keys.
    """
    clean = {}
    for k, v in overrides.items():
        if k not in _EDITABLE:
            continue
        clean[k] = _coerce(k, v)      # raises on invalid -> whole call aborts
    if "STRATEGY" in clean:
        import strategies              # imported lazily to avoid a circular import
        if clean["STRATEGY"] not in strategies._STRATEGY_CLASSES:
            raise ValueError(f"unknown strategy: {clean['STRATEGY']!r}")
    for k, v in clean.items():
        globals()[k] = v
    if persist:
        _save_settings()
    return clean


def _save_settings():
    data = {k: globals()[k] for k in _EDITABLE}
    _os.makedirs(_os.path.dirname(_SETTINGS_FILE), exist_ok=True)
    tmp = _SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        _json.dump(data, f, indent=2)
    _os.replace(tmp, _SETTINGS_FILE)


def _load_settings():
    try:
        with open(_SETTINGS_FILE, encoding="utf-8") as f:
            data = _json.load(f)
    except (OSError, ValueError):
        return
    for k, v in data.items():
        if k in _EDITABLE:
            try:
                globals()[k] = _coerce(k, v)
            except ValueError:
                pass      # ignore a bad persisted value, keep the default


_load_settings()          # apply persisted overrides at import time
