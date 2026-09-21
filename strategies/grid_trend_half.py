"""
Strategy 5 — "Grid Trend + Slope, half-scale ($0.50 / -$5)"

Based on Strategy 2 (slope-confirmed entries), with a smaller target AND a
smaller stop, kept in the same proportion:
  - Profit target: +$0.50 (was +$1.00)
  - Basket stop:   -$5.00  (was -$10.00)
  - Grid + entry filter: unchanged (grid from config).

WHY
  Slower markets like EUR/USD grind in small ranges, so a +$1 target (10 pips on
  a single 0.01 trade) can take a while. A +$0.50 target needs only ~5 pips, so
  wins come faster and more often. Crucially the stop is halved TOO (-$5), so the
  win:loss RATIO stays the same as Strategy 2 (~1:10) — unlike Strategy 3, which
  cut only the stop and broke the ratio. This is the balanced "scale it down"
  experiment for slow instruments.

CONFIG USED
  Same as Strategy 2, with profit_target=0.5 and basket_stop=-5.0 set here. Grid
  still comes from config.GRID_STEP (0.0010 = 10 pips for EUR/USD).
"""

from .grid_trend_confirmed import GridTrendConfirmed


class GridTrendHalf(GridTrendConfirmed):
    key = "grid_trend_half"
    name = "Grid Trend + Slope, $0.50/-$5 (v5)"
    description = ("Strategy 2 scaled down: +$0.50 target and -$5 stop (same 1:10 "
                  "ratio) for slow markets like EUR/USD.")

    profit_target = 0.5
    basket_stop = -5.0
