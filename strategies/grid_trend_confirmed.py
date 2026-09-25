"""
Strategy 2 — "Grid Trend + Slope Confirmation" (the improved filter)

IDENTICAL to Strategy 1 (grid_trend.py) in every way — grid, +$ target, basket
stop — EXCEPT the entry filter:

  It only opens a basket when the MA's SLOPE agrees with the price side:
    - BUY  only if price is above the MA AND the MA is rising.
    - SELL only if price is below the MA AND the MA is falling.
    - Otherwise (price and slope disagree, e.g. chop around the MA) it opens
      nothing and waits.

WHY
  In testing, every losing basket was a counter-trend basket (a SELL fighting an
  uptrend, or vice-versa) that gridded into the move and hit the stop. Requiring
  the slope to confirm skips those entries. This is the "real fix" — kept as a
  SEPARATE strategy so it can be compared head-to-head against the original.

CONFIG USED
  TREND_MA_PERIOD, TREND_SLOPE_LOOKBACK, plus everything Strategy 1 uses.
"""

from .grid_trend import GridTrend


class GridTrendConfirmed(GridTrend):
    key = "grid_trend_confirmed"
    name = "Grid Trend + Slope (v2)"
    description = ("Improved: same grid, but only opens when the MA slope confirms "
                  "the direction (skips counter-trend entries).")

    def signal(self, ctx):
        """Price vs MA, but only if the MA slope agrees. Else None (skip)."""
        override = getattr(ctx, "trend_override", None)
        if override in ("BUY", "SELL"):
            return override      # manual trend from the dashboard wins
        c = ctx.config
        period = self._p("trend_ma_period", "TREND_MA_PERIOD")
        ma_now = ctx.ma(period, 0)
        if ma_now is None:
            return None
        base = "BUY" if ctx.mid > ma_now else "SELL"

        ma_prev = ctx.ma(period, getattr(c, "TREND_SLOPE_LOOKBACK", 3))
        if ma_prev is None:
            return None
        slope = ma_now - ma_prev
        if base == "BUY" and slope > 0:
            return "BUY"
        if base == "SELL" and slope < 0:
            return "SELL"
        return None      # price and MA slope disagree -> skip (no counter-trend)
