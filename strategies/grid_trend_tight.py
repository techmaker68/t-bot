"""
Strategy 3 — "Grid Trend + Slope, tight stop"

IDENTICAL to Strategy 2 (grid_trend_confirmed.py) — same slope-confirmed entry,
same grid, same +$1 target — EXCEPT the basket stop is tightened from -$10 to
-$5.

WHY
  With a +$1 target and a -$10 stop, a single losing basket wipes out ~10
  winning ones (the win:loss size ratio is ~1:10). Halving the stop to -$5 makes
  one loss cost only ~5 wins, which needs a lower win rate to stay profitable.

THE TRADE-OFF (why we TEST it rather than assume it's better)
  A tighter stop also triggers MORE often: some baskets that would have recovered
  from -$6 back to +$1 will now be cut at -$5 instead. So the win rate is
  expected to DROP. Whether the smaller-but-more-frequent losses beat the
  larger-but-rarer ones is exactly what this experiment measures.

CONFIG USED
  Same as Strategy 2, but BASKET_STOP is overridden to -5.0 here (config.py's
  BASKET_STOP is ignored for this strategy).
"""

from .grid_trend_confirmed import GridTrendConfirmed


class GridTrendTight(GridTrendConfirmed):
    key = "grid_trend_tight"
    name = "Grid Trend + Slope, -$5 stop (v3)"
    description = ("Strategy 2 with a tighter -$5 basket stop (vs -$10) to cut "
                  "losses sooner.")

    basket_stop = -5.0      # the only change from Strategy 2
