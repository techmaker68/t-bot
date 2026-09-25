"""
Strategy 11 — "Grid Pip Scalp" (based on v7)

Same entry and grid as Strategy 7 (30-minute slope-confirmed trend, adds a grid
level each time price moves GRID_STEP against the basket), with ONE change to
the exit:

  v7 closes the WHOLE basket when the COMBINED floating P&L reaches +PROFIT_TARGET.
  This strategy instead closes EACH position INDIVIDUALLY the moment that single
  position is green by `take_profit_usd` (about one gold "pip"). Winners peel off
  one at a time; only losing legs stay open (and keep gridding).

  The whole-basket safety STOP is kept exactly as v7's, so a basket that grids
  into a sustained move is still cut at BASKET_STOP.

WHY / THE HONEST CAVEAT
  In a clean trend the first trade goes green almost immediately and scalps out,
  then re-opens — this is "scalp little by little". But the risk is ASYMMETRIC:
  each win banks only ~$0.10, while a basket that grids the wrong way still risks
  the full BASKET_STOP. One stopped basket erases a LOT of pip-scalps, so the
  basket stop (and the trend filter that avoids counter-trend baskets) is what
  keeps this viable. Demo experiment.

CONFIG USED
  Inherits v7's trend (trend_ma_period=6), GRID_STEP, MAX_TRADES, BASKET_STOP,
  LOT. PROFIT_TARGET is NOT used (replaced by the per-position take_profit_usd).
"""

import time

from .base import Decision
from .grid_trend_fast30m import GridTrendFast30m


class GridPipScalp(GridTrendFast30m):
    key = "grid_pip_scalp"
    name = "Grid Pip Scalp (v11)"
    description = ("v7 entry + grid, but each position closes on its own at "
                  "~1 pip profit instead of a combined basket target.")

    trend_ma_period = 6        # 30-minute trend, inherited from v7

    # Close EACH position individually once its OWN floating profit (already
    # net of the spread it paid at entry) reaches this many account dollars.
    # On XAUUSD at 0.01 lot, $0.10 is about one 0.10 gold "pip". This REPLACES
    # v7's combined basket target. Raise it (e.g. 0.50, 1.00) for bigger scalps
    # if the spread makes +$0.10 too hard to hit cleanly.
    take_profit_usd = 0.10

    # After ANY close (a pip take-profit or the basket stop), wait this many
    # seconds before opening a NEW trade or adding a grid level. Exits are
    # never delayed — only new entries wait.
    reentry_cooldown = 2.0

    def __init__(self, config):
        super().__init__(config)
        self._cooldown_until = 0.0   # wall-clock time entries may resume

    def params(self):
        # Show the per-position take-profit where the dashboard prints the
        # basket target, so the Targets panel reflects how this strategy exits.
        p = super().params()
        p["PROFIT_TARGET"] = self.take_profit_usd
        return p

    def evaluate(self, ctx):
        stop = self._p("basket_stop", "BASKET_STOP")
        grid = self._p("grid_step", "GRID_STEP")
        max_trades = self._p("max_trades", "MAX_TRADES")
        now = time.time()

        # 1) Whole-basket safety stop FIRST, on the open floating P&L (as in v7).
        #    Banked pip-scalps are not counted here, so the stop is measured on
        #    the remaining (losing) legs only — it cuts sooner, never later.
        #    Start the re-entry cooldown when we close (loss).
        if ctx.count and ctx.pnl <= stop:
            self._cooldown_until = now + self.reentry_cooldown
            return Decision.close("stop")

        # 2) Per-position take-profit: close ANY one position that is green by at
        #    least take_profit_usd. One per tick; other green legs close on the
        #    following ticks. (Empty basket afterwards is recorded by the engine.)
        #    Start the re-entry cooldown when we close (profit).
        for p in ctx.positions:
            if (p.profit + p.swap) >= self.take_profit_usd:
                self._cooldown_until = now + self.reentry_cooldown
                return Decision.close_one(
                    p.ticket,
                    note=f"pip take-profit {p.profit + p.swap:+.2f}",
                )

        # New trades (open/grid) wait until the cooldown after the last close
        # expires. Exits above are never gated by this.
        if now < self._cooldown_until:
            return Decision.hold(
                f"cooldown {self._cooldown_until - now:.1f}s after close"
            )

        # 3) No basket open -> open the first trade if the trend is confirmed.
        if ctx.count == 0:
            direction = self.signal(ctx)
            if direction is None:
                return Decision.hold("no confirmed trend")
            return Decision.open(direction, self.lot_for(1))

        # 4) Basket open -> add a grid level if price moved `grid` against it.
        direction = ctx.direction
        anchor = ctx.worst_entry(direction)
        if ctx.count < max_trades and anchor is not None:
            moved_against = (
                (direction == "BUY" and ctx.mid <= anchor - grid) or
                (direction == "SELL" and ctx.mid >= anchor + grid)
            )
            if moved_against:
                return Decision.add(direction, self.lot_for(ctx.count + 1))

        return Decision.hold(f"holding {ctx.count} trades")
