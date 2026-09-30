"""
Strategy — "EMA200 Trend (1-minute, single trade)"

A standalone single-trade trend follower, separate from every grid strategy so it
can't affect their logic. Built to run on the 1-minute chart:

  - TIMEFRAME should be M1 (set it in the Config tab). Everything below reads M1
    candles.
  - Trend from the EMA200 (exponential MA of the last `TREND_EMA_PERIOD` closed
    candles, default 200):
      * the latest CLOSED 1-min candle ABOVE the EMA200  -> trend BULLISH -> BUY
      * a 1-min candle CLOSES BELOW the EMA200            -> trend BEARISH -> SELL
    Using the last *closed* candle (not the live tick) keeps the signal stable
    within the forming minute instead of flipping on every tick.
  - ONE trade at a time (no grid): opens a single trade in the trend direction.
  - Exits the open trade on:
      * TRAILING PROFIT-LOCK — once floating profit first reaches `trail_start`
        ($1.50) it arms a trailing lock; if profit then gives back `trail_giveback`
        ($0.50) from its highest point, it closes and banks the winner. The peak
        keeps trailing up while the move runs, so a strong trend is NOT capped, or
      * a TREND FLIP  — a candle closes back across the EMA200 against the trade, or
      * the BASKET_STOP safety (combined loss cap, e.g. -$10).

CONFIG USED
  TREND_EMA_PERIOD (200), BASKET_STOP, LOT. TIMEFRAME should be "M1".
  Trailing knobs (trail_start / trail_giveback) are strategy defaults; the
  Backtest tab can override them per run.
"""

from .grid_trend import GridTrend
from .base import Decision


class EMA200Trend(GridTrend):
    key = "ema200_trend"
    name = "EMA200 Trend (M1, single trade)"
    description = ("Single trade on M1: long while the last closed candle is above "
                  "the EMA200, short when a candle closes below it. Trailing "
                  "profit-lock (arms at +$1.50); exits on the lock, an EMA200 "
                  "trend flip, or the basket stop. No grid. Set TIMEFRAME=M1.")

    max_trades = 1                       # single trade, no grid
    trend_ema_period = None              # None -> config.TREND_EMA_PERIOD (200)

    # Trailing profit-lock (in account dollars, on the single open trade): arm once
    # floating profit first reaches `trail_start`, then close if it gives back
    # `trail_giveback` from its peak. The peak trails up with the move, so a strong
    # trend is not capped. Set trail_start = None to disable (flip/stop-only exit).
    trail_start = 1.5
    trail_giveback = 0.5

    # Optional fixed take-profit instead of / in addition to the trail. Off by
    # default (the trailing lock is the profit exit). If on, closes at +PROFIT_TARGET.
    use_profit_target = False

    # ATR-adaptive stop / trail (off by default). When use_atr is True the
    # DOLLAR trail above is replaced by levels scaled to current volatility (ATR,
    # in PRICE units, over atr_period bars), so they widen in fast markets and
    # tighten in calm ones:
    #   * stop      = close if price runs `atr_stop_mult` x ATR against the entry
    #   * trail arm = arm once price is `atr_arm_mult` x ATR in your favour
    #   * give-back = close if it then retraces `atr_giveback_mult` x ATR from peak
    # The dollar BASKET_STOP still applies as an outer safety in both modes.
    # Set atr_arm_mult = 0 to ride to the trend flip (ATR stop only, no trail-lock).
    use_atr = False
    atr_period = 14
    atr_stop_mult = 2.0
    atr_arm_mult = 1.5
    atr_giveback_mult = 1.0

    def __init__(self, config):
        super().__init__(config)
        if self.trail_start is not None and (
                self.trail_start <= 0 or self.trail_giveback <= 0):
            raise ValueError("trail_start and trail_giveback must be positive")
        self._reset_trade()

    def _reset_trade(self):
        self._ticket = None
        self._peak_pnl = None
        self._peak_fav = 0.0        # peak favourable PRICE excursion (ATR mode)
        self._armed = False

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

        # 1) Outer dollar safety stop (applies in BOTH modes).
        if ctx.pnl <= stop:
            return Decision.close("stop")

        atr = ctx.atr(self.atr_period) if self.use_atr else None
        if atr and atr > 0:
            # --- ATR-adaptive stop / trailing lock (in PRICE units) ---
            entry = pos.price_open
            fav = (ctx.bid - entry) if held == "BUY" else (entry - ctx.ask)
            if fav > self._peak_fav:
                self._peak_fav = fav
            # ATR stop: price ran atr_stop_mult x ATR against the entry.
            if fav <= -self.atr_stop_mult * atr:
                return Decision.close("atr_stop")
            # ATR trailing lock: arm at atr_arm_mult x ATR profit, exit on giveback.
            if self.atr_arm_mult:
                if not self._armed and self._peak_fav >= self.atr_arm_mult * atr:
                    self._armed = True
                if self._armed and (self._peak_fav - fav) >= self.atr_giveback_mult * atr:
                    return Decision.close("atr_trail")
        else:
            # --- Fixed dollar take-profit / trailing lock ---
            if self.use_profit_target:
                target = self._p("profit_target", "PROFIT_TARGET")
                if ctx.pnl >= target:
                    return Decision.close("target")
            if self.trail_start is not None:
                if not self._armed and self._peak_pnl >= self.trail_start:
                    self._armed = True
                if self._armed and (self._peak_pnl - ctx.pnl) >= self.trail_giveback:
                    return Decision.close("trail_lock")

        # Trend flip -> close (the opposite side opens next loop).
        trend = self._trend(ctx)
        if trend is not None and trend != held:
            return Decision.close("trend-flip")

        return Decision.hold(
            f"riding {held} / pnl ${ctx.pnl:.2f}"
            + (" [locked]" if self._armed else ""))

    def params(self):
        p = super().params()
        p["TREND_EMA_PERIOD"] = self._p("trend_ema_period", "TREND_EMA_PERIOD")
        p["PROFIT_TARGET"] = self.trail_start or 0    # shown as the trail arm level
        p.pop("GRID_STEP", None)                      # no grid
        return p
