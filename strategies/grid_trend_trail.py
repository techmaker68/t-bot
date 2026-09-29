"""
Strategy 13 — "Grid Trend + Trailing Profit" (based on v7)

IDENTICAL to Strategy 7 (grid_trend_fast30m: 30-min slope-confirmed trend + grid)
in entries, gridding and the basket stop — EXCEPT the take-profit:

  v7 closes the basket at a FIXED +$1 (PROFIT_TARGET).
  This version instead TRAILS the basket profit:
    * arm the trailing exit once combined basket P&L first reaches `trail_arm`
      (default +$1.00),
    * then close the basket if it gives back `trail_giveback` from its PEAK.
  So a basket that keeps running past +$1 is let to run, and only closed when it
  pulls back — instead of always capping the win at exactly +$1.

  The basket STOP is unchanged (-$10) and everything else — 30-min trend, grid
  spacing, max trades, lot — is inherited from v7.

CONFIG USED
  Inherits v7's trend (trend_ma_period=6), GRID_STEP, MAX_TRADES, LOT.
  Its own basket_stop (-$10) and trail_arm / trail_giveback. PROFIT_TARGET from
  config is NOT used (replaced by the trailing exit).
"""

from .base import Decision
from .grid_trend_fast30m import GridTrendFast30m


class GridTrendTrail(GridTrendFast30m):
    key = "grid_trend_trail"
    name = "Trend + Trailing (v13, no grid)"
    description = ("30-min trend, ONE trade at a time (grid removed — never adds "
                  "into a loser). Trailing take-profit: arm at +$1.5, then close "
                  "on a give-back from the peak. Stop -$10.")

    trend_ma_period = 6        # 30-minute trend, inherited from v7
    basket_stop = -10.0        # unchanged from the request ("stop remains at 10")
    # GRID REMOVED: pinned to a single position so it can never add into a losing
    # move (that was the source of the -$70 baskets). Everything else is kept.
    max_trades = 1

    # Trailing basket profit:
    trail_arm = 1.5            # arm the trail once basket P&L first reaches this
    trail_giveback = 0.5       # close if basket gives back this much from its peak

    def __init__(self, config):
        super().__init__(config)
        if self.trail_arm <= 0 or self.trail_giveback <= 0:
            raise ValueError("trail_arm and trail_giveback must be positive")
        self._reset_trail()

    def _reset_trail(self):
        self._peak = None
        self._armed = False

    def params(self):
        p = super().params()
        p["PROFIT_TARGET"] = self.trail_arm    # show the arm level as the target
        p["BASKET_STOP"] = self.basket_stop
        return p

    def evaluate(self, ctx):
        stop = self._p("basket_stop", "BASKET_STOP")
        grid = self._p("grid_step", "GRID_STEP")
        max_trades = self._p("max_trades", "MAX_TRADES")

        # No basket -> open the first trade if the 30-min trend is confirmed.
        if ctx.count == 0:
            self._reset_trail()
            direction = self.signal(ctx)
            if direction is None:
                return Decision.hold("no confirmed trend")
            return Decision.open(direction, self.lot_for(1))

        # Basket stop (unchanged from v7).
        if ctx.pnl <= stop:
            return Decision.close("stop")

        # Trailing profit: track the peak, arm at +trail_arm, exit on give-back.
        if self._peak is None or ctx.pnl > self._peak:
            self._peak = ctx.pnl
        if not self._armed and ctx.pnl >= self.trail_arm:
            self._armed = True
        if self._armed and (self._peak - ctx.pnl) >= self.trail_giveback:
            return Decision.close("trail_profit")

        # Grid: add a trade when price moved a grid step against the basket
        # (identical to v7 / GridTrend).
        direction = ctx.direction
        anchor = ctx.worst_entry(direction)
        if ctx.count < max_trades and anchor is not None:
            moved_against = (
                (direction == "BUY" and ctx.mid <= anchor - grid) or
                (direction == "SELL" and ctx.mid >= anchor + grid))
            if moved_against:
                return Decision.add(direction, self.lot_for(ctx.count + 1))

        return Decision.hold(
            f"holding {ctx.count} / pnl ${ctx.pnl:.2f}"
            + (" [trailing]" if self._armed else ""))
