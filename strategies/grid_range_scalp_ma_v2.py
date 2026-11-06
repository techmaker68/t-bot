"""
Strategy — "Range Scalp — MA6 trend (v2)"

v2 of the MA6 range scalper. Identical to grid_range_scalp_ma EXCEPT it uses the
v2 base (RangeScalpV2): the band re-centers on EACH basket's entry so the break
loss is bounded (fixes the "SELL basket stuck at -$81 inside the band" case), and
the leg count comes from config.RANGE_BURST (dashboard-editable, default 2). Trend
= MA6 (price vs the 30-min MA, same as Plain Scalp / Layered). v1 is kept
unchanged. Demo only, fixed 0.01 lot.
"""

from .range_scalp_v2_base import RangeScalpV2


class GridRangeScalpMaV2(RangeScalpV2):
    key = "grid_range_scalp_ma_v2"
    name = "Range Scalp — MA6 trend (v2)"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.91->0.94, less bleed)
    description = ("v2: entry-anchored band (bounded break loss) + dashboard burst "
                  "(RANGE_BURST, default 6). TREND = MA6 (price vs the 30-min MA, "
                  "same as Plain Scalp / Layered): BUY above, SELL below. Demo only.")

    def _range_direction(self, ctx):
        # MA6 trend: price vs the 6-period MA on config.TIMEFRAME (same as v1).
        ma = ctx.ma(self._p("trend_ma_period", "TREND_MA_PERIOD"), 0)
        if ma is None:
            return None
        return "BUY" if ctx.mid > ma else "SELL"
