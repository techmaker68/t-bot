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
  - WIN  (closed at target) -> step up to the next level (bigger basket) ONLY IF
    the account balance can carry it (see BALANCE GATE below); otherwise HOLD the
    current level and keep banking until the balance grows enough.
  - LOSS (closed at the optional stop) -> level = 0  (reset to Basket 1), if
    EB_RESET_ON_LOSS. NOTE: a "loss" is only detected when a basket actually closes
    red — which needs EB_BASKET_STOP set (or a manual close). With the stop OFF
    (default) a losing burst just WAITS for a retrace and never resets.

TAKE-PROFIT — scaled by lots (same idea as the martingale): target =
  EB_BASE_PROFIT × (total_lots / LOT), so every basket closes on a ~$1 favorable
  move and banks total_lots × ~$100 — bigger basket banks more (0.03→$3, 0.08→$8,
  0.20→$20, 0.48→$48), exactly the stepping-equity shape.

BALANCE GATE (EB_GUARD_MOVE): a win only steps the level UP if the live account
balance can absorb a $EB_GUARD_MOVE adverse price move at the NEXT level's size
(required = next total_lots × $100 × EB_GUARD_MOVE). If not, the level is HELD and
the strategy keeps opening the SAME-size basket, banking wins, until the balance
(grown by those wins) can carry the step. 0 = gate off. Only gates stepping UP; a
loss still resets as usual. Balance unknown (backtest/offline) never blocks.
  e.g. $EB_GUARD_MOVE=15, balance $150: base 3×0.01 and 4×0.02 (need $120) are OK,
  but 5×0.04 (need $300) is held until the balance reaches $300.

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
        self._gate_hold = False  # last win could NOT step up (balance gate) -> held

    # ---- per-level sizing (config-driven, dashboard-editable) ----
    # `level=None` means "the current level"; pass an explicit level to size a
    # PROSPECTIVE basket (used by the balance gate to price the next level).
    def _legs(self, level=None):
        lv = self._level if level is None else level
        base = int(getattr(self.config, "EB_BASE_LEGS", 3) or 3)
        step = int(getattr(self.config, "EB_LEG_STEP", 1) or 0)
        cap = int(getattr(self.config, "EB_MAX_LEGS", 12) or 12)
        return max(1, min(base + step * lv, cap))

    def _lot(self, level=None):
        lv = self._level if level is None else level
        base = float(self._p("base_lot", "LOT"))
        mult = float(getattr(self.config, "EB_LOT_MULT", 2.0) or 1.0)
        capl = float(getattr(self.config, "EB_MAX_LOT", 1.0) or 1.0)
        return max(0.01, min(round(base * (mult ** lv), 2), capl))

    # ---- BALANCE GATE: only step up when the account can carry the next level ----
    def _total_lots_at(self, level):
        """Whole-basket lots a given level would open (legs × per-leg lot, capped)."""
        return self._legs(level) * self._lot(level)

    def _required_balance(self, level):
        """Balance needed to safely carry `level`: enough to absorb a
        $EB_GUARD_MOVE adverse move at that basket's size. For gold, 0.01 lot ≈ $1
        per $1 move, so $/$-move = total_lots × 100, and the account must cover
        EB_GUARD_MOVE of them. 0 guard -> 0 (gate off)."""
        guard = float(getattr(self.config, "EB_GUARD_MOVE", 0.0) or 0.0)
        if guard <= 0:
            return 0.0
        return self._total_lots_at(level) * 100.0 * guard

    def _can_afford(self, level, ctx):
        """True if the live balance can carry `level` (or the gate is off / balance
        unknown — in which case we never block)."""
        req = self._required_balance(level)
        if req <= 0:
            return True
        try:
            bal = ctx.balance()
        except Exception:
            bal = None
        if bal is None:
            return True            # unknown (backtest/offline) -> don't block
        return bal >= req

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
                # Balance gate: only step UP if the account can carry the next
                # level; otherwise HOLD this level and keep banking until it can.
                if self._can_afford(self._level + 1, ctx):
                    self._level += 1
                    self._gate_hold = False
                else:
                    self._gate_hold = True
            elif self._pending == "loss" and reset_on_loss:
                self._level = 0
                self._gate_hold = False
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
        gate = ""
        if getattr(self, "_gate_hold", False):
            gate = (f" [held @L{self._level}: need "
                    f"${self._required_balance(self._level + 1):.0f} for L{self._level + 1}]")
        return Decision.hold(
            f"L{self._level}: {ctx.count}/{self._legs()} legs x{self._lot()} "
            f"-> target ${tp:.0f}{gate}")

    def params(self):
        p = super().params()
        p["LOT"] = f"{self._lot()} (L{self._level}, {self._legs()} legs)"
        p["MAX_TRADES"] = self.max_trades
        p["PROFIT_TARGET"] = f"${float(getattr(self.config, 'EB_BASE_PROFIT', 1.0)):.2g}×lots"
        stop = float(getattr(self.config, "EB_BASKET_STOP", 0.0) or 0.0)
        p["BASKET_STOP"] = stop if stop < 0 else "off"
        guard = float(getattr(self.config, "EB_GUARD_MOVE", 0.0) or 0.0)
        if guard > 0:
            nxt = self._level + 1
            held = " (HELD — balance<need)" if getattr(self, "_gate_hold", False) else ""
            p["LEVEL_GATE"] = (f"${self._required_balance(nxt):.0f} to reach L{nxt} "
                               f"(survive ${guard:g} move){held}")
        else:
            p["LEVEL_GATE"] = "off"
        return p
