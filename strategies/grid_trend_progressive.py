"""
Strategy 4 — "Grid Trend + Slope, progressive lots"

Based on Strategy 2 (slope-confirmed entries), with three changes:
  - Grid gap widened to $4 (from $2) so trades don't stack up as fast.
  - Basket stop kept at -$10.
  - PROGRESSIVE lot sizing: each deeper grid trade is bigger.
        trade 1 = 0.01,  trade 2 = 0.02,  trade 3 = 0.03,  ... (+0.01 per level)

WHY
  With flat lots, a reversal has to travel a long way back to turn the basket
  green. By making the DEEPER trades larger, a small reversal from the bottom of
  the grid moves the basket P&L a lot more (the big recent lots dominate), so it
  reaches +$1 faster and more reliably.

THE TRADE-OFF (why we TEST it)
  Bigger deep lots cut both ways: they recover faster on a reversal, but they
  also lose money faster while price keeps running against the basket — so the
  -$10 stop is reached sooner (in price terms). Higher intensity: better wins,
  but a losing basket burns to the stop quicker. This experiment measures whether
  the faster recoveries outweigh that.

CONFIG USED
  Same as Strategy 2, with grid_step=4.0 and progressive lots (base = config.LOT,
  +0.01 per level) set here.
"""

from .grid_trend_confirmed import GridTrendConfirmed


class GridTrendProgressive(GridTrendConfirmed):
    key = "grid_trend_progressive"
    name = "Grid Trend + Slope, progressive lots (v4)"
    description = ("Strategy 2 with a $4 grid, -$10 stop, and progressive lots "
                  "(0.01, 0.02, 0.03 ... +0.01 per grid level).")

    grid_step = 4.0
    basket_stop = -10.0     # explicit (same as default)
    lot_step = 0.01         # each deeper trade is 0.01 larger
