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
      * a TREND FLIP  — a candle closes back across the EMA200 against the trade
        (the natural "the trend is now the other way" exit), or
      * the BASKET_STOP safety (combined loss cap, e.g. -$10).
    It deliberately does NOT use a small fixed profit target by default — capping
    winners is what kills a trend follower's edge. Flip `use_profit_target = True`
    if you ever want the fixed +PROFIT_TARGET exit back.

CONFIG USED
  TREND_EMA_PERIOD (200), BASKET_STOP, LOT. TIMEFRAME should be "M1".
  (PROFIT_TARGET only if use_profit_target is turned on.)
"""

from .grid_trend import GridTrend
from .base import Decision


class EMA200Trend(GridTrend):
    key = "ema200_trend"
    name = "EMA200 Trend (M1, single trade)"
    description = ("Single trade on M1: long while the last closed candle is above "
                  "the EMA200, short when a candle closes below it. Exits on an "
                  "EMA200 trend flip or the basket stop. No grid. Set TIMEFRAME=M1.")

    max_trades = 1                       # single trade, no grid
    trend_ema_period = None              # None -> config.TREND_EMA_PERIOD (200)
    use_profit_target = False            # ride the trend; exit on flip/stop, not a fixed +$ target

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

        # 1) Exits on the open trade.
        if ctx.count:
            if ctx.pnl <= stop:
                return Decision.close("stop")
            if self.use_profit_target:
                target = self._p("profit_target", "PROFIT_TARGET")
                if ctx.pnl >= target:
                    return Decision.close("target")
            trend = self._trend(ctx)
            if trend is not None and trend != ctx.direction:
                return Decision.close("trend-flip")     # EMA200 flipped against us
            return Decision.hold(f"holding {ctx.direction} (EMA200 trend)")

        # 2) Flat -> open a single trade in the EMA200 trend direction.
        direction = self._trend(ctx)
        if direction is None:
            return Decision.hold("waiting for EMA200 history")
        return Decision.open(direction, self.lot_for(1))

    def params(self):
        p = super().params()
        p["TREND_EMA_PERIOD"] = self._p("trend_ema_period", "TREND_EMA_PERIOD")
        # A single-trade EMA follower ignores grid depth / grid MA length.
        p.pop("GRID_STEP", None)
        return p
