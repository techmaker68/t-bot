"""
Strategy — "EMA200 Trend (1-minute, single trade)"

A standalone single-trade trend follower, separate from every grid strategy so it
can't affect their logic. Built to run on the 1-minute chart:

  - TIMEFRAME should be M1 (set it in the Config tab). Everything below reads M1
    candles.
  - Trend from the EMA200 (exponential MA of the last `TREND_EMA_PERIOD` closed
    candles, default 200):
      * the latest CLOSED candle ABOVE the EMA200  -> trend BULLISH -> BUY
      * a candle CLOSES BELOW the EMA200            -> trend BEARISH -> SELL
    Using the last *closed* candle (not the live tick) keeps the signal stable
    within the forming candle instead of flipping on every tick.
  - ONE trade at a time (no grid): opens a single trade in the trend direction.
  - Exits the open trade on:
      * TRAILING PROFIT-LOCK — arm at `trail_start` ($1.50), close on a
        `trail_giveback` ($0.50) give-back from the peak, or
      * a TREND FLIP — a candle closes back across the EMA200 against the trade, or
      * the BASKET_STOP safety (combined loss cap, e.g. -$18).

  RE-ENTRY PULLBACK COOLDOWN (`REENTRY_PULLBACK`, both directions)
    After a SAME-direction exit (trailing lock / stop / target), don't re-open the
    same side at the same price — wait for price to pull back this many dollars
    first (buy the dip in an uptrend, sell the rip in a downtrend). This turns the
    immediate re-entry into a better-priced one and skips churning a continuing
    pullback. A genuine TREND FLIP still opens the opposite side immediately (the
    cooldown is cleared). 0 (or None -> config.REENTRY_PULLBACK) = disabled.

CONFIG USED
  TREND_EMA_PERIOD (200), REENTRY_PULLBACK ($8), BASKET_STOP, LOT. TIMEFRAME M1.
  Trailing knobs (trail_start / trail_giveback) are strategy defaults; the
  Backtest tab can override them, plus REENTRY_PULLBACK, per run.
"""

from .grid_trend import GridTrend
from .base import Decision


class EMA200Trend(GridTrend):
    key = "ema200_trend"
    name = "EMA200 Trend (M1, single trade)"
    description = ("Single trade: long while the last closed candle is above the "
                  "EMA200, short when a candle closes below it. Trailing profit-lock, "
                  "and a re-entry pullback cooldown (waits for a $ pullback before "
                  "re-opening the same side). Exits on lock, trend flip, or stop. "
                  "No grid. Set TIMEFRAME=M1.")

    max_trades = 1                       # single trade, no grid
    trend_ema_period = None              # None -> config.TREND_EMA_PERIOD (200)

    # Trailing profit-lock (account $, on the single open trade): arm once floating
    # profit first reaches `trail_start`, then close if it gives back
    # `trail_giveback` from its peak. None -> read config.TRAIL_START /
    # config.TRAIL_GIVEBACK (dashboard-tunable). TRAIL_START = 0 disables the lock
    # (ride to the trend flip / stop = "flip-only").
    trail_start = None
    trail_giveback = None

    # Optional fixed take-profit instead of the trail. Off by default.
    use_profit_target = False

    # Re-entry pullback cooldown, in price dollars (both directions). None reads
    # config.REENTRY_PULLBACK (default $8); 0 = disabled (immediate re-entry).
    # Measured from the PROFIT-exit price (which sits near the recent high, since
    # the trailing lock fires just below the peak): after a winning exit, wait for
    # price to fall this far before re-buying the same side (buy the dip). A stop
    # exit does not arm it by default (see cooldown_after_stop), so the "exit near
    # a low" edge case is avoided.
    reentry_pullback = None

    # Whether a STOP exit also arms the pullback cooldown. Default False: after a
    # stop the market has ALREADY pulled back (that's why the stop hit), so
    # requiring a further pullback before re-entering is usually wrong — either
    # re-enter now (the dip is done) or let a trend flip take the other side. The
    # cooldown then applies only to PROFIT exits (trail-lock / target), where price
    # is near a high and waiting for a dip makes sense.
    cooldown_after_stop = False

    # ATR-adaptive stop / trail (off by default). When use_atr is True the DOLLAR
    # trail is replaced by ATR-scaled levels (see mt5_client.atr). The dollar
    # BASKET_STOP still applies as an outer safety. atr_arm_mult = 0 -> ATR stop
    # only (ride to the flip, no trail-lock).
    use_atr = False
    atr_period = 14
    atr_stop_mult = 2.0
    atr_arm_mult = 1.5
    atr_giveback_mult = 1.0

    def __init__(self, config):
        super().__init__(config)
        # trail_start / trail_giveback bounds are enforced by config validators
        # (TRAIL_START >= 0, TRAIL_GIVEBACK > 0); nothing to validate here.
        self._reset_trade()
        # {"dir","ref"}: after a same-direction exit, hold that side out until price
        # pulls back REENTRY_PULLBACK from `ref`. None = no cooldown pending.
        self._reenter_gate = None

    def _reset_trade(self):
        self._ticket = None
        self._peak_pnl = None
        self._peak_fav = 0.0        # peak favourable PRICE excursion (ATR mode)
        self._armed = False

    def _arm_cooldown(self, direction, price):
        """After a PROFIT exit, hold the same side out until price pulls back
        `reentry_pullback` from this exit price. price is the exit mid."""
        pb = self._p("reentry_pullback", "REENTRY_PULLBACK")
        self._reenter_gate = {"dir": direction, "ref": price} if pb else None

    def _trend(self, ctx):
        """BULLISH ('BUY') / BEARISH ('SELL') from the last CLOSED candle vs the
        EMA200. None while there isn't enough history to compute the EMA."""
        override = getattr(ctx, "trend_override", None)
        if override in ("BUY", "SELL"):
            return override             # manual trend from the dashboard wins
        ema = ctx.ema(self._p("trend_ema_period", "TREND_EMA_PERIOD"))
        if ema is None:
            return None
        ref = ctx.trend_close()          # last completed candle close (live) / bar close (backtest)
        return "BUY" if ref >= ema else "SELL"

    def signal(self, ctx):
        return self._trend(ctx)

    def evaluate(self, ctx):
        stop = self._p("basket_stop", "BASKET_STOP")

        # ---- Flat: open a single trade in the EMA200 trend direction ----
        if ctx.count == 0:
            self._reset_trade()
            direction = self._trend(ctx)
            if direction is None:
                return Decision.hold("waiting for EMA200 history")

            # Re-entry pullback cooldown (both directions). A trend FLIP (opposite
            # side) is not gated — the gate only holds out the SAME direction.
            pb = self._p("reentry_pullback", "REENTRY_PULLBACK")
            gate = self._reenter_gate
            if pb and gate is not None and gate["dir"] == direction:
                pulled = ((direction == "BUY" and ctx.mid <= gate["ref"] - pb) or
                          (direction == "SELL" and ctx.mid >= gate["ref"] + pb))
                if not pulled:
                    return Decision.hold(
                        f"{direction} cooldown: waiting for a ${pb:.0f} pullback "
                        f"from {gate['ref']:.2f}")

            self._reenter_gate = None
            return Decision.open(direction, self.lot_for(1))

        # ---- Holding: manage the single position ----
        held = ctx.direction
        pos = ctx.positions[0]
        if self._ticket != pos.ticket:          # new trade -> start tracking it
            self._ticket = pos.ticket
            self._peak_pnl = ctx.pnl
            self._peak_fav = 0.0
            self._armed = False
        if ctx.pnl > self._peak_pnl:
            self._peak_pnl = ctx.pnl

        # 1) Outer dollar safety stop (both modes). By default this does NOT arm
        #    the cooldown: the market already pulled back to hit the stop, so
        #    requiring a further pullback before re-entering would be wrong.
        if ctx.pnl <= stop:
            if self.cooldown_after_stop:
                self._arm_cooldown(held, ctx.mid)
            return Decision.close("stop")

        atr = ctx.atr(self.atr_period) if self.use_atr else None
        if atr and atr > 0:
            # --- ATR-adaptive stop / trailing lock (in PRICE units) ---
            entry = pos.price_open
            fav = (ctx.bid - entry) if held == "BUY" else (entry - ctx.ask)
            if fav > self._peak_fav:
                self._peak_fav = fav
            if fav <= -self.atr_stop_mult * atr:
                self._arm_cooldown(held, ctx.mid)
                return Decision.close("atr_stop")
            if self.atr_arm_mult:
                if not self._armed and self._peak_fav >= self.atr_arm_mult * atr:
                    self._armed = True
                if self._armed and (self._peak_fav - fav) >= self.atr_giveback_mult * atr:
                    self._arm_cooldown(held, ctx.mid)
                    return Decision.close("atr_trail")
        else:
            # --- Fixed dollar take-profit / trailing lock ---
            if self.use_profit_target:
                target = self._p("profit_target", "PROFIT_TARGET")
                if ctx.pnl >= target:
                    self._arm_cooldown(held, ctx.mid)
                    return Decision.close("target")
            arm = self._p("trail_start", "TRAIL_START")
            if arm:                                  # 0 / None -> trailing off (flip-only)
                give = self._p("trail_giveback", "TRAIL_GIVEBACK")
                if not self._armed and self._peak_pnl >= arm:
                    self._armed = True
                if self._armed and (self._peak_pnl - ctx.pnl) >= give:
                    self._arm_cooldown(held, ctx.mid)
                    return Decision.close("trail_lock")

        # Trend flip -> clear cooldown, close (the opposite side opens next loop).
        trend = self._trend(ctx)
        if trend is not None and trend != held:
            self._reenter_gate = None
            return Decision.close("trend-flip")

        return Decision.hold(
            f"riding {held} / pnl ${ctx.pnl:.2f}"
            + (" [locked]" if self._armed else ""))

    def params(self):
        p = super().params()
        p["TREND_EMA_PERIOD"] = self._p("trend_ema_period", "TREND_EMA_PERIOD")
        p["REENTRY_PULLBACK"] = self._p("reentry_pullback", "REENTRY_PULLBACK")
        p["TRAIL_START"] = self._p("trail_start", "TRAIL_START")
        p["TRAIL_GIVEBACK"] = self._p("trail_giveback", "TRAIL_GIVEBACK")
        p["PROFIT_TARGET"] = self._p("trail_start", "TRAIL_START") or 0   # trail arm level
        p.pop("GRID_STEP", None)                      # no grid
        return p
