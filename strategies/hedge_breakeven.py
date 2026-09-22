"""
Strategy 9 — "Hedge Break-even"

A variant of Strategy 8 (Hedge Recovery) with a different hedge philosophy: the
hedges are pure CUSHION, never profit-takers.

DIFFERENCE FROM v8
  - v8 HARVESTS each hedge at +$0.50 (banks profit, removes the cushion).
  - v9 lets hedges STACK and stay open to cushion the drawdown continuously, then
    closes each one at BREAK-EVEN as price comes back to its entry (banks nothing,
    but never turns a hedge into a realized loss).

HOW IT WORKS
  1. Grid the core (buys) to `hedge_after_trades` (3).
  2. On each further adverse step, open ANOTHER opposite hedge (they stack up).
  3. Each hedge is "armed" once it reaches `hedge_arm` profit (i.e. price has
     fallen meaningfully below it).
  4. When an armed hedge's profit falls back to ~`hedge_be_band` (price returned
     to its entry), close it — at break-even. Hedges unwind oldest-first as price
     recovers, never eating into the core's recovery.
  5. Exit everything at +$1 total (open + banked), or the -$15 hard backstop.

HONEST NOTE
  Break-even hedges contribute ~0 to the final P&L (minus a little spread each),
  so they do not directly reduce the loss — their value is DELAYING the backstop
  so the core can survive a dip and recover to break-even. Best case is ~flat or
  +$1; it still depends on price reverting. Demo experiment vs v8.

CONFIG USED
  Inherits target/backstop/grid/trend from Strategy 8. Its own: hedge_arm,
  hedge_be_band.
"""

from .base import Decision
from .hedge_recovery import HedgeRecovery


class HedgeBreakeven(HedgeRecovery):
    key = "hedge_breakeven"
    name = "Hedge Break-even (v9)"
    description = ("Hedges stack to cushion the drawdown and are closed at "
                  "break-even as price returns; +$1 target, -$15 backstop.")

    trend_ma_period = 6    # 30-min trend (6 x M5), like v7 — opens baskets faster
    hedge_after_trades = 2  # start hedging after 2 core trades (more cushion room)
    hedge_arm = 0.3        # $ profit a hedge must reach before we watch it
    hedge_be_band = 0.0    # close an armed hedge when its profit falls to <= this

    def __init__(self, config):
        super().__init__(config)
        self._armed = set()   # tickets of hedges that have reached hedge_arm

    def evaluate(self, ctx):
        grid = self._p("grid_step", "GRID_STEP")
        base_lot = self._p("base_lot", "LOT")
        max_trades = self._p("max_trades", "MAX_TRADES")

        # 1) No positions -> reset armed set, open the core.
        if ctx.count == 0:
            self._armed = set()
            direction = self.signal(ctx)
            if direction is None:
                return Decision.hold("no confirmed trend")
            return Decision.open(direction, base_lot)

        total = ctx.total
        if total >= self.profit_target:
            return Decision.close("target")
        if total <= self.backstop:
            return Decision.close("backstop")

        # 2) Core = majority side; hedges = the opposite side.
        buys = [p for p in ctx.positions if p.type == 0]
        sells = [p for p in ctx.positions if p.type == 1]
        if len(buys) >= len(sells):
            core_dir, core, hedges, hedge_dir = "BUY", buys, sells, "SELL"
        else:
            core_dir, core, hedges, hedge_dir = "SELL", sells, buys, "BUY"

        # 3) Arm hedges that reached the arm profit; forget any closed tickets.
        self._armed &= {p.ticket for p in ctx.positions}
        for h in hedges:
            if (h.profit + h.swap) >= self.hedge_arm:
                self._armed.add(h.ticket)

        # 4) Close an armed hedge that has returned to break-even.
        for h in hedges:
            if h.ticket in self._armed and (h.profit + h.swap) <= self.hedge_be_band:
                return Decision.close_one(h.ticket, note="hedge break-even")

        # 5) Add a trade on a further adverse move (core first, then STACK hedges).
        # Anchor on the DEEPEST currently-open trade (not the last action). When
        # a hedge closes, this moves back up to the next open trade, so the level
        # it vacated re-opens as soon as price falls back to it (fixed grid
        # levels) — rather than skipping a grid step below the closed hedge.
        anchor = ctx.worst_entry(core_dir)
        # Only open when price is at/past the next level AND moving in the
        # ADVERSE direction (falling for a BUY core, rising for a SELL core).
        # This stops a hedge from instantly re-opening the moment it closes at
        # break-even (when price is moving the favourable way through the level).
        moving_adverse = (ctx.prev_mid is None or
                          (core_dir == "BUY" and ctx.mid < ctx.prev_mid) or
                          (core_dir == "SELL" and ctx.mid > ctx.prev_mid))
        adverse = moving_adverse and (
            (core_dir == "BUY" and ctx.mid <= anchor - grid) or
            (core_dir == "SELL" and ctx.mid >= anchor + grid))
        if adverse and len(ctx.positions) < max_trades:
            if len(core) < self.hedge_after_trades:
                return Decision.add(core_dir, base_lot)      # grid the core
            return Decision.add(hedge_dir, base_lot)          # stack another hedge

        return Decision.hold(f"core {len(core)} / hedge {len(hedges)} "
                             f"/ armed {len(self._armed)} / total ${total:.2f}")
