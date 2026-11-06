"""
Strategy — "Range Scalp — Breakout direction"

Version 1 of the range scalper. Shares the auto-adjusting range band from
RangeScalpBase (break = stop, re-range 50/50 on every break). The TREND here is
set by the BREAKOUT itself: whichever edge price last broke decides the side the
next basket scalps —
    break the UPPER limit -> trade BUY (and the band re-ranges up)
    break the LOWER limit -> trade SELL (and the band re-ranges down)
So the market's own break picks the direction; it rides a trend by re-ranging the
same way price keeps breaking, and flips when price breaks back the other way.

Until the FIRST break there is no direction, so it waits (holds) — the market has
to declare a side before it scalps.

Everything else (band, break-stop, re-range, basket scalp machinery) is inherited.
Isolated to this key; no other strategy is affected. Demo only, fixed 0.01 lot.

CONFIG (class attrs): range_width, break_buffer (inherited), plus all Grid Basket
Scalp knobs (profit_target, max_trades, burst_open, confirm_checks, ...).
"""

from .range_scalp_base import RangeScalpBase


class GridRangeScalpBreak(RangeScalpBase):
    key = "grid_range_scalp_break"
    name = "Range Scalp — Breakout direction"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.93->0.97, less bleed)
    description = ("Auto-adjusting range band: scalps inside, closes on a break "
                  "(the stop) and re-ranges 50/50 at the breakout. TREND = whichever "
                  "edge last broke (BUY on an up-break, SELL on a down-break). Rides "
                  "trends, flips on a reverse break. Demo only.")

    def _range_direction(self, ctx):
        # Direction = the side price last broke. None until the first break, so the
        # strategy waits for the market to declare a direction before scalping.
        return self._last_break_dir
