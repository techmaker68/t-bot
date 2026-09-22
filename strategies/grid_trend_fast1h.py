"""
Strategy 6 — "Grid Trend + Slope, 1-hour trend"

IDENTICAL to Strategy 2 (slope-confirmed grid) EXCEPT the trend filter uses a
shorter, faster moving average:

  - Trend MA = 12 bars on M5 = 1 HOUR (vs Strategy 2's 50 bars = ~4 hours).

WHY
  The trade data shows baskets close in ~1 minute on average (95% under 5 min),
  yet Strategy 2 picks direction from a 4-hour trend — a huge mismatch. A 1-hour
  trend reacts to far more recent price action, which should align entries better
  with the quick moves this strategy actually trades.

TRADE-OFF (why we TEST it)
  A shorter MA is noisier and flips direction more often, which can reintroduce
  the whipsaw / counter-trend entries the slope filter was added to avoid. This
  experiment measures whether faster-but-noisier beats slower-but-steadier.

CONFIG USED
  Same as Strategy 2, with trend_ma_period=12 set here. Everything else
  (grid, target, stop, slope confirmation) is inherited unchanged.
"""

from .grid_trend_confirmed import GridTrendConfirmed


class GridTrendFast1h(GridTrendConfirmed):
    key = "grid_trend_fast1h"
    name = "Grid Trend + Slope, 1h trend (v6)"
    description = ("Strategy 2 but the trend filter uses a 1-hour MA (12 on M5) "
                  "instead of ~4h, to fit fast baskets.")

    trend_ma_period = 12       # 12 x M5 = 1 hour
