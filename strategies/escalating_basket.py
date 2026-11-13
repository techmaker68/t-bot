"""
Strategy — "Escalating Basket (compounding)"

The OTHER clip pattern: a basket is a BURST of several equal legs opened at once;
when it closes in profit the NEXT basket is BIGGER — more legs AND a bigger lot —
so size compounds up after each win (anti-martingale / pyramid-after-win). This is
the "equity steps up, lots grow 0.04 -> 0.08 -> 0.10" behaviour from the video.

NOT the same as `martingale_grid` (which adds bigger legs WITHIN one basket as it
LOSES). Here every leg in a basket is the SAME size, they all open together and move
together, and the growth happens BETWEEN baskets, only after a win.

HOW IT WORKS (level starts at 0)
  legs = EB_BASE_LEGS + EB_LEG_STEP × level        (capped at EB_MAX_LEGS)
  lot  = LOT × EB_LOT_MULT ^ level                 (capped at EB_MAX_LOT)
  Basket 1 (L0): 3 × 0.01    Basket 2 (L1): 4 × 0.02
  Basket 3 (L2): 5 × 0.04    Basket 4 (L3): 6 × 0.08 ...   (defaults: +1 leg, ×2 lot)

  - FLAT -> open the whole burst at once (engine burst, all legs same lot).
  - OPEN -> just HOLD the burst (no adds) until the scaled target, then CLOSE.
  - WIN  (closed at target) -> level += 1  (next basket bigger).
  - LOSS (closed at the optional stop) -> level = 0  (reset to Basket 1), if
    EB_RESET_ON_LOSS. NOTE: a "loss" is only detected when a basket actually closes
    red — which needs EB_BASKET_STOP set (or a manual close). With the stop OFF
    (default) a losing burst just WAITS for a retrace and never resets.

TAKE-PROFIT — scaled by lots (same idea as the martingale): target =
  EB_BASE_PROFIT × (total_lots / LOT), so every basket closes on a ~$1 favorable
  move and banks total_lots × ~$100 — bigger basket banks more (0.03→$3, 0.08→$8,
  0.20→$20, 0.48→$48), exactly the stepping-equity shape.

TREND / SIDE: plain Grid-Basket trend (MA6, cross-only); manual override wins.
No ADX gate. Demo only — a losing burst at a HIGH level (big legs × big lot) is a
big floating loss with no auto-exit unless you set EB_BASKET_STOP.

IMPORTANT: escalation keys off THIS strategy's own target/stop close. Leave the
universal Basket-trail and Basket-profit-target overrides OFF, or a basket closed by
them won't be counted as a win/loss and the level won't move.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class EscalatingBasket(GridBasketScalp):
    key = "escalating_basket"
    name = "Escalating Basket (compounding)"
    adx_min = 0
    description = ("Compounding burst: a basket is N equal legs opened at once; each "
                   "WIN grows the next basket (+1 leg, ×2 lot), a loss resets to the "
                   "start. Banks step up like the clip. No adds within a basket. "
                   "Demo only — a losing burst has no auto-exit unless you set a stop.")

    trend_ma_period = 6
    base_lot = None            # None -> config.LOT (0.01 start)
    profit_target = None       # scaled target replaces the flat $ target
    basket_stop = None         # optional EB_BASKET_STOP read in evaluate()
    new_basket_delay = 0.0     # no cool-down between baskets
    confirm_checks = 1         # open immediately on a trend
    _default_basket_burst = 3  # UI hint only

    def __init__(self, config):
        super().__init__(config)
        self._level = 0          # 0 = base; +1 per win, 0 on a reset-loss
        self._pending = None     # 'win' | 'loss' outcome of the just-closed basket

    # ---- per-level sizing (config-driven, dashboard-editable) ----
    def _legs(self):
        base = int(getattr(self.config, "EB_BASE_LEGS", 3) or 3)
        step = int(getattr(self.config, "EB_LEG_STEP", 1) or 0)
        cap = int(getattr(self.config, "EB_MAX_LEGS", 12) or 12)
        return max(1, min(base + step * self._level, cap))

    def _lot(self):
        base = float(self._p("base_lot", "LOT"))
        mult = float(getattr(self.config, "EB_LOT_MULT", 2.0) or 1.0)
        capl = float(getattr(self.config, "EB_MAX_LOT", 1.0) or 1.0)
        return max(0.01, min(round(base * (mult ** self._level), 2), capl))

    @property
    def burst_open(self):
        """Engine reads this to open the whole basket at once (N equal legs)."""
        return self._legs()

    @property
    def max_trades(self):
        return int(getattr(self.config, "EB_MAX_LEGS", 12) or 12)

    def lot_for(self, trade_index):
        # every leg in a basket is the SAME size (this level's lot)
        return self._lot()

    def evaluate(self, ctx):
        base_profit = float(getattr(self.config, "EB_BASE_PROFIT", 1.0) or 1.0)
        base = float(self._p("base_lot", "LOT"))
        stop = float(getattr(self.config, "EB_BASKET_STOP", 0.0) or 0.0)   # 0 = OFF
        reset_on_loss = bool(getattr(self.config, "EB_RESET_ON_LOSS", True))

        # Apply the last basket's outcome once we're FLAT, before opening the next.
        if ctx.count == 0 and self._pending is not None:
            if self._pending == "win":
                self._level += 1
            elif self._pending == "loss" and reset_on_loss:
                self._level = 0
            self._pending = None

        # Scaled target: grows with total lots -> closes on a ~fixed favorable move.
        total_lots = sum(float(getattr(p, "volume", 0.0) or 0.0) for p in ctx.positions)
        tp = base_profit * (total_lots / base) if (ctx.count and base > 0) else base_profit

        # 1) EXITS first — scaled target (WIN) or the optional hard stop (LOSS).
        if ctx.count:
            if ctx.pnl >= tp:
                self._pending = "win"
                return Decision.close("target")
            if stop < 0 and ctx.pnl <= stop:
                self._pending = "loss"
                return Decision.close("stop")

        # 2) FLAT -> open the whole burst for this level (burst_open opens N legs).
        if ctx.count == 0:
            direction = self.signal(ctx)
            if direction is None:
                self._confirm_dir = None
                self._confirm_n = 0
                return Decision.hold("waiting for a trend")
            if self._confirm_dir == direction:
                self._confirm_n += 1
            else:
                self._confirm_dir = direction
                self._confirm_n = 1
            need = max(1, int(getattr(self, "confirm_checks", 1) or 1))
            if self._confirm_n < need:
                return Decision.hold(f"confirming {direction} {self._confirm_n}/{need}")
            return Decision.open(direction, self._lot())

        # 3) BASKET OPEN -> hold the burst to target/stop (no adds within a basket).
        self._confirm_dir = None
        self._confirm_n = 0
        return Decision.hold(
            f"L{self._level}: {ctx.count}/{self._legs()} legs x{self._lot()} "
            f"-> target ${tp:.0f}")

    def params(self):
        p = super().params()
        p["LOT"] = f"{self._lot()} (L{self._level}, {self._legs()} legs)"
        p["MAX_TRADES"] = self.max_trades
        p["PROFIT_TARGET"] = f"${float(getattr(self.config, 'EB_BASE_PROFIT', 1.0)):.2g}×lots"
        stop = float(getattr(self.config, "EB_BASKET_STOP", 0.0) or 0.0)
        p["BASKET_STOP"] = stop if stop < 0 else "off"
        return p
