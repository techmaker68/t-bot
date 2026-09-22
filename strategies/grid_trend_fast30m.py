"""
Strategy 7 — "Grid Trend + Slope, 30-minute trend"

IDENTICAL to Strategy 2 (slope-confirmed grid) EXCEPT an even shorter trend MA:

  - Trend MA = 6 bars on M5 = 30 MINUTES (vs Strategy 2's ~4 hours, and v6's 1h).

WHY
  Baskets close in ~1 minute on average, so a 30-minute trend is the closest of
  our variants to the actual hold time. It reacts fastest to recent momentum.
  This is the "as scalpy as sensible" end of the trend-length experiment — paired
  with v6 (1h) and v2 (4h) it brackets the question of how short is too short.

TRADE-OFF
  The shortest MA here, so the noisiest — most direction flips, highest whipsaw
  risk. If win rate collapses vs v6/v2, 30 min is too short.

CONFIG USED
  Same as Strategy 2, with trend_ma_period=6 set here.
"""

from .grid_trend_confirmed import GridTrendConfirmed


class GridTrendFast30m(GridTrendConfirmed):
    key = "grid_trend_fast30m"
    name = "Grid Trend + Slope, 30m trend (v7)"
    description = ("Strategy 2 but the trend filter uses a 30-min MA (6 on M5), "
                  "the fastest trend variant.")

    trend_ma_period = 6        # 6 x M5 = 30 minutes
