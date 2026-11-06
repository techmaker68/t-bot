"""
Strategy — "Range Scalp — MA6 trend"

Version 2 of the range scalper. Shares the SAME auto-adjusting range band as the
breakout version (break = stop, re-range 50/50 on every break). The only
difference is the TREND source: here the direction comes from the MA6 trend —
price vs the 6-period MA on config.TIMEFRAME (6 x M5 = the 30-minute MA), exactly
the trend Plain Scalp and Layered use —
    price ABOVE the MA6 -> trade BUY
    price BELOW the MA6 -> trade SELL
So MA6 picks which way to scalp; the range decides WHEN to stop (break) and where
to re-center. In effect: Plain Scalp, but confined to a band that stops the basket
on a break and follows price by re-ranging.

Everything else (band, break-stop, re-range, basket scalp machinery) is inherited.
Isolated to this key; no other strategy is affected. Demo only, fixed 0.01 lot.

CONFIG (class attrs): range_width, break_buffer (inherited), trend_ma_period (=6,
inherited from GridBasketScalp), plus all Grid Basket Scalp knobs.
"""

from .range_scalp_base import RangeScalpBase


class GridRangeScalpMa(RangeScalpBase):
    key = "grid_range_scalp_ma"
    name = "Range Scalp — MA6 trend"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.92->0.96, less bleed)
    description = ("Auto-adjusting range band: scalps inside, closes on a break "
                  "(the stop) and re-ranges 50/50 at the breakout. TREND = MA6 "
                  "(price vs the 30-min MA, same as Plain Scalp / Layered): BUY "
                  "above, SELL below. Demo only.")

    def _range_direction(self, ctx):
        # MA6 trend: price vs the 6-period MA on config.TIMEFRAME (cross-only),
        # the same direction rule Plain Scalp / Layered use.
        ma = ctx.ma(self._p("trend_ma_period", "TREND_MA_PERIOD"), 0)
        if ma is None:
            return None
        return "BUY" if ctx.mid > ma else "SELL"
