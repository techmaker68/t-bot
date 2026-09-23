"""
Strategy 8 — "Hedge Recovery"

An experiment in reducing the loss on baskets that would otherwise hit the stop,
by hedging the losing side and harvesting the hedge profits.

HOW IT WORKS
  1. Open a core trade in the slope-confirmed direction (like Strategy 2).
  2. Grid the CORE normally up to `hedge_after_trades` (default 3) trades.
  3. Once the core is that deep and price keeps moving against it, instead of
     adding more core trades, open ONE trade in the OPPOSITE direction (a hedge).
     A hedge of 0.01 against a 0.03 core slows the loss (net exposure shrinks).
  4. When that hedge reaches `hedge_harvest` profit (default +$0.50), CLOSE it and
     bank the profit. If price keeps going, open another hedge, harvest again.
  5. Hold the core and keep harvesting until the WHOLE thing (open P&L + all
     banked hedge profits) recovers to +$1 -> close everything (win).
  6. Hard **backstop**: if the total ever falls to `backstop` (default -$15),
     close everything. This caps the risk that removing the normal stop creates.

WHY / THE HONEST CAVEAT
  Harvesting hedges banks real profit that offsets the core's unrealised loss, so
  many baskets that used to hit -$10 will now grind back to break-even or +$1.
  BUT there is no tight stop any more: in a sustained trend the core bleeds (more
  slowly) toward the -$15 backstop, which is a bigger loss than the old -$10. It
  trades a small bounded loss for \"usually recovers, occasionally larger loss.\"
  Demo experiment — watch the tail.

CONFIG USED
  Inherits the slope-confirmed entry and grid distance from Strategy 2. Its own:
  hedge_after_trades, hedge_harvest, profit_target, backstop.
"""

from .base import Decision
from .grid_trend_confirmed import GridTrendConfirmed


class HedgeRecovery(GridTrendConfirmed):
    key = "hedge_recovery"
    name = "Hedge Recovery (v8)"
    description = ("Grids the core, then hedges the losing side and harvests each "
                  "hedge's profit; recovers to +$1 or a -$15 hard backstop.")

    profit_target = 1.0
    backstop = -3.0             # hard floor on TOTAL (open + banked)
    hedge_after_trades = 3      # core trades before hedging starts
    hedge_harvest = 0.5         # $ profit at which a hedge is closed (harvested)
    trend_ma_period = 6         # M5 x 6 = 30-minute trend (faster, more responsive)

    def params(self):
        p = super().params()
        p["BASKET_STOP"] = self.backstop     # show the backstop as the stop
        return p

    def evaluate(self, ctx):
        grid = self._p("grid_step", "GRID_STEP")
        base_lot = self._p("base_lot", "LOT")

        # 1) No positions -> open the core in the slope-confirmed direction.
        if ctx.count == 0:
            direction = self.signal(ctx)
            if direction is None:
                return Decision.hold("no confirmed trend")
            return Decision.open(direction, base_lot)

        total = ctx.total     # open floating P&L + profit already banked

        # 2) Exits, on the TOTAL (so banked hedge profit counts).
        if total >= self.profit_target:
            return Decision.close("target")
        if total <= self.backstop:
            return Decision.close("backstop")

        # 3) Core = the majority side; hedge = the opposite side.
        buys = [p for p in ctx.positions if p.type == 0]
        sells = [p for p in ctx.positions if p.type == 1]
        if len(buys) >= len(sells):
            core_dir, core, hedges, hedge_dir = "BUY", buys, sells, "SELL"
        else:
            core_dir, core, hedges, hedge_dir = "SELL", sells, buys, "BUY"

        # 4) Harvest a hedge that has reached the harvest profit.
        for h in hedges:
            if (h.profit + h.swap) >= self.hedge_harvest:
                return Decision.close_one(h.ticket, note="harvest hedge")

        # 5) Add a trade when price has moved a grid step further against the core.
        # Anchor on the DEEPEST currently-open trade so a vacated hedge level
        # re-opens when price falls back to it (fixed grid levels). Only open
        # when price is also moving in the ADVERSE direction, so a hedge doesn't
        # instantly re-open the moment it closes.
        anchor = ctx.worst_entry(core_dir)
        moving_adverse = (ctx.prev_mid is None or
                          (core_dir == "BUY" and ctx.mid < ctx.prev_mid) or
                          (core_dir == "SELL" and ctx.mid > ctx.prev_mid))
        adverse = moving_adverse and (
            (core_dir == "BUY" and ctx.mid <= anchor - grid) or
            (core_dir == "SELL" and ctx.mid >= anchor + grid))
        if adverse:
            if len(core) < self.hedge_after_trades:
                return Decision.add(core_dir, base_lot)      # keep gridding the core
            if len(hedges) == 0:
                return Decision.add(hedge_dir, base_lot)     # open a hedge (opposite)
            # a hedge is already open -> wait for it to harvest

        return Decision.hold(f"core {len(core)} / hedge {len(hedges)} "
                             f"/ total ${total:.2f}")
