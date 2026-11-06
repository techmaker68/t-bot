"""
Strategy — "Range Scalp — Breakout direction (v2)"

v2 of the breakout range scalper. Identical to grid_range_scalp_break EXCEPT it
uses the v2 base (RangeScalpV2): the band re-centers on EACH basket's entry so the
break loss is bounded, and the leg count comes from config.RANGE_BURST (dashboard-
editable, default 2). Trend = whichever edge last broke. v1 is kept unchanged.
Demo only, fixed 0.01 lot.
"""

from .range_scalp_v2_base import RangeScalpV2


class GridRangeScalpBreakV2(RangeScalpV2):
    key = "grid_range_scalp_break_v2"
    name = "Range Scalp — Breakout direction (v2)"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.92->0.95, less bleed)
    description = ("v2: entry-anchored band (bounded break loss) + dashboard burst "
                  "(RANGE_BURST, default 6). TREND = whichever edge last broke (BUY "
                  "on an up-break, SELL on a down-break). Demo only.")

    def _range_direction(self, ctx):
        # Direction = the side price last broke; None until the first break.
        return self._last_break_dir
