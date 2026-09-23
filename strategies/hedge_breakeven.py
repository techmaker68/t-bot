"""
Strategy 9 — experimental core-only profit target.

Core direction stays fixed for the entire basket.

Hedge volume cannot exceed core volume. An armed hedge receives
a close instruction when its floating P&L falls to the configured
exit band. Execution can still produce a loss.

IMPORTANT:
- Start with no existing bot positions.
- An unknown basket after restart is managed only by the total
  backstop; additions and individual closes are blocked.
- Reliable restart recovery requires persisted engine basket state.
- ctx.total must contain correctly reconciled realized + floating P&L.
"""

import math

from .base import Decision
from .hedge_recovery import HedgeRecovery


class HedgeBreakeven(HedgeRecovery):
    key = "hedge_breakeven"
    name = "Hedge Break-even (v9)"
    description = (
        "Fixed core direction; volume-capped hedges; "
        "$1 core floating target; total basket backstop."
    )

    trend_ma_period = 6

    hedge_after_trades = 2
    hedge_arm = 0.10

    # Begin requesting closure slightly above zero.
    # This is a buffer, NOT a guarantee of a non-negative fill.
    hedge_be_band = 0.05
    hedge_unarmed_stop = -0.10  # demo starting value, account currency

    # 1.0 permits full hedging, but never net opposite exposure.
    # A fully hedged basket largely locks its directional P&L
    # until a hedge is removed.
    max_hedge_ratio = 1.0

    def __init__(self, config):
        super().__init__(config)
        if not 0 <= self.hedge_be_band < self.hedge_arm:
            raise ValueError("Require 0 <= hedge_be_band < hedge_arm")
        if self.hedge_unarmed_stop >= 0:
            raise ValueError("hedge_unarmed_stop must be negative")
        self.log = lambda message: None  # engine supplies ticket-level logger
        self._reset()

    def _reset(self):
        self._core_dir = None
        self._pending_core_dir = None
        self._core_tickets = set()
        self._hedge_tickets = set()
        self._armed = set()
        self._closing = {}
        self._hedging_started = False
        # Deepest (most adverse) price any hedge has been opened at THIS round.
        # Persists after a hedge closes, so a new hedge only opens on a genuine
        # new extreme (anti-churn). None until the first hedge opens.
        self._deepest_hedge_price = None

    @staticmethod
    def _position_direction(position):
        if position.type == 0:
            return "BUY"
        if position.type == 1:
            return "SELL"
        return None

    @staticmethod
    def _position_pnl(position):
        return float(position.profit) + float(position.swap)

    def evaluate(self, ctx):
        positions = list(ctx.positions)

        # This assumes the engine distinguishes a successful empty
        # position query from an API failure. The strategy cannot
        # repair an API failure that the engine disguises as [].
        if ctx.count != len(positions):
            return Decision.hold("inconsistent position snapshot")

        # No positions: prepare a new basket.
        if not positions:
            self._reset()

            direction = self.signal(ctx)
            if direction not in ("BUY", "SELL"):
                return Decision.hold("no confirmed trend")

            base_lot = float(self._p("base_lot", "LOT"))
            if not math.isfinite(base_lot) or base_lot <= 0:
                return Decision.hold("invalid base lot")

            # Do not classify a basket as opened yet.
            # Confirm direction from the next position snapshot.
            self._pending_core_dir = direction
            return Decision.open(direction, base_lot)

        total = float(ctx.total)
        if not math.isfinite(total):
            return Decision.hold("invalid basket P&L")

        # Whole-basket exits always take priority.
        # if total <= self.backstop:
        #     return Decision.close("backstop")

        # Confirm the original core from positions following our
        # initial OPEN decision. Never use the majority side.
        if self._core_dir is None:
            expected = self._pending_core_dir

            if expected is None:
                return Decision.hold(
                    "unknown basket after restart: "
                    "backstop only; recovery state required"
                )

            if any(
                self._position_direction(p) != expected
                for p in positions
            ):
                return Decision.hold(
                    "unexpected positions after initial entry"
                )

            self._core_dir = expected
            self._pending_core_dir = None

        core_dir = self._core_dir
        hedge_dir = "SELL" if core_dir == "BUY" else "BUY"

        core = []
        hedges = []

        for position in positions:
            direction = self._position_direction(position)

            if direction == core_dir:
                core.append(position)
            elif direction == hedge_dir:
                hedges.append(position)
            else:
                return Decision.hold("unknown position type")

        current_core_tickets = {p.ticket for p in core}
        current_hedge_tickets = {p.ticket for p in hedges}

        # A ticket must never change its assigned role.
        if (
            self._core_tickets & current_hedge_tickets
            or self._hedge_tickets & current_core_tickets
        ):
            return Decision.hold("position role mismatch")

        self._core_tickets = current_core_tickets
        self._hedge_tickets = current_hedge_tickets

        # Forget closed hedge tickets, never arm core tickets.
        self._armed.intersection_update(current_hedge_tickets)
        self._closing = {t: r for t, r in self._closing.items()
                         if t in current_hedge_tickets}
        if hedges:
            self._hedging_started = True
            # Record the deepest hedge entry seen (retained after it closes).
            deepest_now = (min(p.price_open for p in hedges) if core_dir == "BUY"
                           else max(p.price_open for p in hedges))
            if self._deepest_hedge_price is None:
                self._deepest_hedge_price = deepest_now
            elif core_dir == "BUY":
                self._deepest_hedge_price = min(self._deepest_hedge_price, deepest_now)
            else:
                self._deepest_hedge_price = max(self._deepest_hedge_price, deepest_now)

        # If the original core disappeared, do not turn remaining
        # hedges into a new core. Request complete basket closure.
        if not core:
            return Decision.close("core_missing")

        # Experimental take-profit: ignore hedge cash flows for this trigger.
        # Still close ALL positions and record their actual combined result.
        # Basket exits depend only on the original core positions.
        # Hedge cash flows remain included in actual recorded basket P&L.
        core_profit = sum(self._position_pnl(p) for p in core)

        if not math.isfinite(core_profit):
            return Decision.hold("invalid core P&L")

        # self.backstop remains -15.00, inherited from HedgeRecovery.
        if core_profit <= self.backstop:
            self.log(
                f"CORE STOP HIT: core floating {core_profit:+.2f}; "
                f"basket total {total:+.2f}; closing ALL positions"
            )
            return Decision.close("core_stop")

        if core_profit >= self.profit_target:
            self.log(
                f"CORE TARGET HIT: core floating {core_profit:+.2f}; "
                f"basket total {total:+.2f}; closing ALL positions"
            )
            return Decision.close("core_target")

        # BUY core: lower SELL entries are encountered first
        # during recovery upward.
        #
        # SELL core: higher BUY entries are encountered first
        # during recovery downward.
        ordered_hedges = sorted(
            hedges,
            key=lambda p: (p.price_open, p.ticket),
            reverse=(core_dir == "SELL"),
        )

        # Finish previously requested exits before considering new ones.
        for hedge in ordered_hedges:
            if hedge.ticket in self._closing:
                return Decision.close_one(
                    hedge.ticket, note=self._closing[hedge.ticket])

        for hedge in ordered_hedges:
            profit = self._position_pnl(hedge)
            reason = None
            if hedge.ticket in self._armed and profit <= self.hedge_be_band:
                reason = "armed hedge recovery exit"
            elif (hedge.ticket not in self._armed
                  and profit <= self.hedge_unarmed_stop):
                reason = "unarmed hedge loss exit"
            if reason:
                self._closing[hedge.ticket] = reason
                self.log(f"HEDGE EXIT TRIGGER #{hedge.ticket}: {reason}; "
                         f"observed P&L {profit:+.2f}")
                return Decision.close_one(hedge.ticket, note=reason)

        grid = float(self._p("grid_step", "GRID_STEP"))
        base_lot = float(self._p("base_lot", "LOT"))
        max_trades = int(self._p("max_trades", "MAX_TRADES"))

        if (
            not math.isfinite(grid)
            or grid <= 0
            or not math.isfinite(base_lot)
            or base_lot <= 0
            or max_trades < 1
        ):
            return Decision.hold("invalid grid configuration")

        if len(positions) >= max_trades:
            return Decision.hold("maximum open positions reached")

        # Preserve the original deepest-open-entry spacing rule.
        prices = [float(p.price_open) for p in positions]
        anchor = min(prices) if core_dir == "BUY" else max(prices)

        # No addition without an observed adverse movement.
        if ctx.prev_mid is None:
            return Decision.hold("waiting for price direction")

        if core_dir == "BUY":
            moving_adverse = ctx.mid < ctx.prev_mid
            at_next_level = ctx.mid <= anchor - grid
        else:
            moving_adverse = ctx.mid > ctx.prev_mid
            at_next_level = ctx.mid >= anchor + grid

        if not (moving_adverse and at_next_level):
            return Decision.hold(
                f"core {len(core)} / hedges {len(hedges)} "
                f"/ armed {len(self._armed)} / total ${total:.2f}"
            )

        # Build the initial core only before hedging begins.
        if len(core) < self.hedge_after_trades:
            if self._hedging_started:
                return Decision.hold(
                    "core reduced while hedged: no automatic refill"
                )
            return Decision.add(core_dir, base_lot)

        # New-extreme-only (anti-churn): once a hedge has been opened this round,
        # a new hedge may only open a full grid step BEYOND the deepest hedge so
        # far — i.e. on a genuine new low/high, not when price oscillates back to
        # a level a stopped hedge already used.
        if self._deepest_hedge_price is not None:
            beyond_deepest = (
                (core_dir == "BUY" and ctx.mid <= self._deepest_hedge_price - 1)
                or (core_dir == "SELL" and ctx.mid >= self._deepest_hedge_price + 1)
            )
            if not beyond_deepest:
                return Decision.hold(
                    f"no new extreme beyond deepest hedge "
                    f"{self._deepest_hedge_price:.2f}"
                )

        core_volume = sum(float(p.volume) for p in core)
        hedge_volume = sum(float(p.volume) for p in hedges)

        permitted_hedge_volume = (
            core_volume * self.max_hedge_ratio
        )

        if hedge_volume + base_lot > permitted_hedge_volume + 1e-9:
            return Decision.hold(
                f"hedge volume cap: "
                f"{hedge_volume:.2f}/{permitted_hedge_volume:.2f} lots"
            )

        return Decision.add(hedge_dir, base_lot)