"""
Strategy — "Grid Basket Scalp — Layered Recovery (park + scalp)"

The TRUE version of "keep scalping while a basket is stuck": when the open basket
sinks to a big floating loss it gets PARKED (frozen, held, no stop of its own),
and a SEPARATE recovery sub-basket starts scalping in the SAME direction — opening
a few legs, closing them the moment that sub-basket alone is +`profit_target`, then
reopening — banking small wins while the parked basket waits for price to come back.

This differs from `grid_basket_scalp_recovery` (which just averages more legs into
ONE basket). Here the two groups are tracked separately by ticket:
  - PARKED group  : the stuck legs. Held until THEY recover to +`profit_target`
                    (price returns), then the whole episode closes green.
  - RECOVERY group: fresh scalps, same direction, closed independently at
                    +`profit_target` and reopened — harvesting the oscillation
                    (great in the kind of range where a basket gets stuck).

WHY IT CAN HELP (and the honest danger)
  In a RANGE (exactly when a basket gets stuck), the recovery scalps harvest the
  up-and-down while the parked basket waits for the mean to return — you earn
  instead of sitting dead underwater. The DANGER is a real TREND: the recovery
  scalps (same direction as the loser) then ALSO get caught, so parked + recovery
  both sink together. That is bounded two ways, unlike a martingale:
    - concurrent legs are capped (`max_trades` parked + `recovery_legs` recovery),
    - a WIDE combined catastrophe `basket_stop` closes EVERYTHING as the last line.
  It does not beat a trend; it just converts dead waiting-time into scalps and caps
  the damage. Demo only, fixed 0.01 lot.

CONFIG (strategy defaults; sweepable from the Backtest tab)
  recovery_trigger (-$60 to PARK + start recovering), recovery_legs (6),
  recovery_target / parked_target (None -> profit_target), max_trades,
  basket_stop (wide catastrophe, MUST be looser than recovery_trigger).
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class GridBasketScalpLayered(GridBasketScalp):
    key = "grid_basket_scalp_layered"
    name = "Grid Basket Scalp — Layered Recovery"
    description = ("When a basket gets stuck at a big loss it is PARKED and a "
                  "separate same-direction recovery basket scalps small wins "
                  "(+$ target, reopen) while the parked one waits for price to "
                  "return. Range-harvesting; bounded leg count + wide catastrophe "
                  "stop. Demo only.")

    recovery_trigger = -50.0   # combined floating $ that PARKS the basket + starts recovery
    recovery_legs = 6          # legs in each recovery sub-basket
    recovery_target = None     # +$ to close the recovery group (None -> profit_target)
    parked_target = None       # +$ the PARKED group must recover to (None -> profit_target)

    # WIDE catastrophe stop on the COMBINED floating — MUST be looser (more negative)
    # than recovery_trigger, or the basket would close before parking. Last line.
    basket_stop = -400.0

    def __init__(self, config):
        super().__init__(config)
        self._in_recovery = False      # True once a basket has been parked
        self._parked = set()           # tickets of the parked (stuck) group
        self._closing_recovery = False # latch: finish closing the recovery group

    def _reset_recovery(self):
        self._in_recovery = False
        self._parked = set()
        self._closing_recovery = False

    def _t_recovery(self):
        v = getattr(self, "recovery_target", None)
        return v if v is not None else self._p("profit_target", "PROFIT_TARGET")

    def _t_parked(self):
        v = getattr(self, "parked_target", None)
        return v if v is not None else self._p("profit_target", "PROFIT_TARGET")

    def evaluate(self, ctx):
        # Flat -> no recovery context; open normally (confirm / window / burst).
        if ctx.count == 0:
            self._reset_recovery()
            return super().evaluate(ctx)

        target = self._p("profit_target", "PROFIT_TARGET")
        stop = self._p("basket_stop", "BASKET_STOP")

        # 1) Combined catastrophe stop (always, both groups together).
        if ctx.total <= stop:
            self._reset_recovery()
            return Decision.close("stop")

        # 2) Finish closing the recovery group once decided (one leg per tick).
        if self._closing_recovery:
            recov = [p for p in ctx.positions if p.ticket not in self._parked]
            if recov:
                return Decision.close_one(recov[0].ticket, "recovery scalp +")
            self._closing_recovery = False     # recovery group flat -> reopen next

        # 3) NORMAL mode: close whole basket at target; PARK it if it sinks.
        if not self._in_recovery:
            if ctx.pnl >= target:
                return Decision.close("target")
            if ctx.pnl <= self.recovery_trigger:
                self._in_recovery = True
                self._parked = set(p.ticket for p in ctx.positions)
                # fall through into recovery handling this same tick
            else:
                # normal top-up of the first basket (parent fills to max_trades)
                max_trades = self._p("max_trades", "MAX_TRADES")
                if ctx.count < max_trades:
                    return Decision.add(ctx.direction, self.lot_for(ctx.count + 1))
                return Decision.hold(f"holding {ctx.count} (waiting for target)")

        # 4) RECOVERY mode: parked group waits; recovery group scalps.
        parked = [p for p in ctx.positions if p.ticket in self._parked]
        recov = [p for p in ctx.positions if p.ticket not in self._parked]
        if not parked:                           # parked gone -> back to normal
            self._reset_recovery()
            return Decision.hold("recovery ended")

        parked_pnl = sum(p.profit for p in parked)
        recov_pnl = sum(p.profit for p in recov)
        direction = ctx.direction

        # Parked basket has recovered -> close EVERYTHING green, end the episode.
        if parked_pnl >= self._t_parked():
            self._reset_recovery()
            return Decision.close("parked-recovered")

        # Recovery sub-basket cycle: BURST-fill -> harvest at +target -> reopen.
        # Hard cap on TOTAL concurrent legs (parked + recovery) — never exceeded,
        # even on a restart that re-adopts an oversized basket.
        max_trades = self._p("max_trades", "MAX_TRADES")
        cap = max_trades + int(self.recovery_legs)
        if recov:
            if recov_pnl >= self._t_recovery():
                self._closing_recovery = True
                return Decision.close_one(recov[0].ticket, "recovery scalp +")
            # top up any legs the burst under-filled (respecting the hard cap)
            want = min(int(self.recovery_legs) - len(recov), cap - ctx.count)
            if want > 0:
                return Decision.add(direction, self.lot_for(ctx.count + 1),
                                    burst=want)
            return Decision.hold(
                f"parked {parked_pnl:+.0f} / recovery riding {recov_pnl:+.1f}")
        # No recovery legs open -> start a fresh recovery BURST (all legs at once).
        want = min(int(self.recovery_legs), cap - ctx.count)
        if want <= 0:
            return Decision.hold(f"parked {parked_pnl:+.0f} (leg cap {cap} reached)")
        return Decision.add(direction, self.lot_for(ctx.count + 1), burst=want)
