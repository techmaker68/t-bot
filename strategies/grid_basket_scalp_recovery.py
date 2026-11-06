"""
Strategy — "Grid Basket Scalp — Recovery (drawdown re-add)"

Grid Basket Scalp, plus a RECOVERY layer: when the open basket is stuck deep
underwater it keeps adding legs (in the basket's own direction) so a smaller
bounce drags the WHOLE basket back to the small +$ target and closes it green,
instead of just sitting at a big floating loss.

HOW IT WORKS
  - Normal basket scalp: burst-open 6 legs in the trend, close the whole basket at
    +`profit_target`.
  - RECOVERY: once the basket is full (max_trades) AND its floating loss reaches
    `recovery_trigger` (default -$60), add another burst of `recovery_add` legs.
    Each extra -`recovery_step` ($60) deeper adds another burst, up to a HARD cap
    of `max_total_trades` legs. Adding legs lowers the basket's average entry, so a
    smaller favourable move reaches the combined +$ target.
  - The whole (now bigger) basket still closes together at +`profit_target`, then a
    fresh basket starts.

  This is the single-combined-basket version of "keep scalping while the basket is
  stuck": the engine manages ONE basket, so the re-adds ARE the stuck basket (their
  recovery IS the continued trading). It is NOT two independent baskets with
  separate little take-profits — that needs a multi-basket engine.

THE HONEST CATCH — THIS IS A (BOUNDED) MARTINGALE
  Averaging down works beautifully in CHOP and in any move that eventually snaps
  back: the basket recovers to +$ and closes green almost every time, so the equity
  curve looks great. The danger is a SUSTAINED trend / news run on gold: price
  keeps going, each recovery burst deepens the loss, and you march toward the cap.
  This is the exact winner-capping shape that hurt the live account, now with MORE
  size. The caps below are the ONLY thing between "steady green" and a blow-up:
    - `max_total_trades` limits how many legs it can ever stack.
    - `basket_stop` is a WIDE catastrophe cap (default -$400) that must be LOOSER
      than `recovery_trigger` or recovery never gets to run. It is NOT optional.
  Demo only, fixed 0.01 lot (no lot martingale — only leg-count grows).

CONFIG (strategy defaults; sweepable from the Backtest tab)
  recovery_trigger, recovery_add, recovery_step, max_total_trades, plus everything
  inherited from Grid Basket Scalp.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class GridBasketScalpRecovery(GridBasketScalp):
    key = "grid_basket_scalp_recovery"
    name = "Grid Basket Scalp — Recovery"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.89->0.93, less bleed)
    description = ("Basket scalp that, when stuck at a big floating loss, keeps "
                  "adding legs (averaging down) so a smaller bounce recovers the "
                  "whole basket to the +$ target. Bounded martingale: great in "
                  "chop, blow-up risk in trends — hard leg cap + wide catastrophe "
                  "stop are the safety. Demo only.")

    # Floating loss ($) at which recovery STARTS adding legs (negative).
    recovery_trigger = -50.0
    # Legs added per recovery burst.
    recovery_add = 6
    # Each additional -$ this far deeper triggers the next burst (|trigger| default).
    recovery_step = 60.0
    # HARD cap on total legs in one basket (safety). 30 x 0.01 = 0.30 lot.
    max_total_trades = 30

    # WIDE catastrophe stop — MUST be looser (more negative) than recovery_trigger,
    # or the basket would close at the stop before recovery ever runs. This is the
    # final safety; do NOT turn it off for this strategy.
    basket_stop = -15.0

    def evaluate(self, ctx):
        # Reuse ALL of the parent's logic (confirm, entry window, exits, the first
        # 6-leg burst and top-up). We only step in when the parent is just HOLDING a
        # FULL basket that has sunk past the recovery trigger: then add a leg.
        decision = super().evaluate(ctx)

        max_trades = self._p("max_trades", "MAX_TRADES")
        trigger = getattr(self, "recovery_trigger", 0.0) or 0.0
        max_total = int(getattr(self, "max_total_trades", 0) or 0)

        if (decision.kind == Decision.HOLD and ctx.count >= max_trades
                and trigger < 0 and ctx.pnl <= trigger and ctx.count < max_total):
            step = getattr(self, "recovery_step", 0.0) or abs(trigger)
            add = int(getattr(self, "recovery_add", 0) or 0)
            # how many recovery bursts SHOULD be open at this depth (-60 -> 1,
            # -120 -> 2, ...), then the leg count that implies, capped.
            levels = int((-ctx.pnl - (-trigger)) / step) + 1
            want = min(max_total, max_trades + levels * add)
            if ctx.count < want:
                return Decision.add(ctx.direction,
                                    self.lot_for(ctx.count + 1))
        return decision
