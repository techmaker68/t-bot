"""
Strategy — "Grid Basket Scalp (video-style)"

A faithful rebuild of the tight-grid basket scalper commonly shown in social
clips (stack several same-direction 0.01 lots, close the WHOLE basket the moment
the combined floating P&L hits a small target, then flip with the trend). It is
just a TUNED preset of the bot's original GridTrend, kept as its own strategy so
none of the others change.

WHAT IT DOES (matches the clip)
  - Direction from a FAST trend (price vs a 30-min MA, cross-only) -> BUY/SELL.
  - Stacks a grid: adds one FIXED 0.01 lot each time price moves `grid_step`
    ($0.50) against the open basket, up to `max_trades` (6). This is the
    "multiple positions open at once" you see in the clip.
  - Closes the ENTIRE basket at +`profit_target` ($2) — every close is green.
  - When the trend crosses, it flips and stacks the other side.

WHY IT LOOKS UNBEATABLE (and the honest catch)
  Every basket only ever closes in profit, so the equity curve looks flawless in
  CHOP (price oscillates, each basket ticks green and exits). The risk is hidden
  in the FLOATING drawdown, not the closed trades: when price runs one way and
  keeps going (a trend or a news spike on gold), the basket never gets its small
  green exit, each added leg deepens the loss, and one runaway basket erases many
  wins. That is the exact winner-capping shape from the live account
  (avg win +$1.57 vs avg loss -$5.79). The `basket_stop` below is the ONLY thing
  standing between "steady green" and a blow-up, so it is NOT optional here.

SAFETY DIFFERENCE FROM THE CLIP
  The clip runs with no visible stop on a tiny account (one bad basket = margin
  call). This preset keeps a hard negative `basket_stop` as a catastrophe cap and
  FIXED lots (no martingale: lot_step = 0). Demo only, 0.01 lot.

CONFIG USED
  All knobs are baked in as strategy defaults (config.py is ignored for them) and
  can be swept from the Backtest tab: grid_step, max_trades, basket_stop. LOT is
  the engine's (0.01). TIMEFRAME should be M5.
"""

from .grid_trend import GridTrend
from .base import Decision


class GridBasketScalp(GridTrend):
    key = "grid_basket_scalp"
    name = "Grid Basket Scalp"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.96->1.05 PF, 3/4 quarters)
    description = ("Burst-stacker: opens several same-side 0.01 lots right away "
                  "(one per loop up to max), closes the WHOLE basket at a small +$ "
                  "target, flips on trend cross. Steady green in chop, blow-up risk "
                  "in trends — the basket stop is the safety. Demo only.")

    # --- Video-style tuning (these override config.py for this strategy) ---
    trend_ma_period = 6      # 6 x M5 = 30-min trend, cross-only -> fast flips
    grid_step = 0.5          # kept for reference; unused when stack_immediately
    max_trades = 6           # stack up to 6 legs (the clip showed ~5)
    profit_target = 2.0      # close the WHOLE basket at +$2 combined
    basket_stop = -60.0      # SAFETY catastrophe cap (the clip runs none)

    # FIXED lot — no martingale. base_lot None -> engine's config.LOT (0.01);
    # lot_step 0.0 means every leg is the same size.
    base_lot = None
    lot_step = 0.0

    # THE KEY DIFFERENCE FROM A CLASSIC GRID: don't wait for a $grid_step adverse
    # move to add. Stack same-direction legs immediately, not on an adverse move.
    # Set False to fall back to GridTrend's adverse-move grid.
    stack_immediately = True

    # BURST OPEN: open this many legs AT ONCE in a single engine cycle (handled by
    # the engine) so all trades appear together — exactly like the clip — instead
    # of one per loop. Matches max_trades so the whole basket opens in one shot.
    burst_open = 6

    # COOL-DOWN before opening a NEW batch after one closes (seconds). Scoped to
    # this strategy only (the engine prefers this over config.NEW_BASKET_DELAY_SEC),
    # so the next burst waits this long instead of re-firing instantly.
    new_basket_delay = 6.0

    # TREND CONFIRMATION before the first order of a basket: the trend direction
    # must read the SAME for this many consecutive checks (~1s each) before a new
    # basket opens. Stops START (or a re-open) from firing the burst on a single
    # tick — it "makes sure" the trend is real first. 1 = open immediately.
    confirm_checks = 3

    # ENTRY BUFFER ($ past the MA/flip line). A new basket opens only once price is
    # at least this far BEYOND the trend MA in the trend direction — i.e. not right
    # at the crossover where a flip is one tick away. BUY needs price >= MA+buffer,
    # SELL needs price <= MA-buffer; while price hugs the MA the bot stays flat and
    # keeps watching (runs every loop, in parallel). 0 = off (open at the cross, as
    # now). Skipped when a MANUAL trend override is set (you chose the side).
    entry_buffer = 0.0

    # MAX STRETCH ($ past the MA). Don't open a new basket when price is already
    # MORE than this far beyond the MA in the trend direction — it's over-extended
    # and likely to snap back (e.g. selling the very bottom of a sharp drop). With
    # entry_buffer this forms an entry WINDOW: buffer <= distance <= max_stretch.
    # 0 = off (no upper cap). Skipped under a manual override.
    max_stretch = 0.0

    def __init__(self, config):
        super().__init__(config)
        self._confirm_dir = None     # direction currently being confirmed
        self._confirm_n = 0          # consecutive checks that agreed so far

    def evaluate(self, ctx):
        """Burst-stack version of the grid: open the batch in the trend direction,
        then close the WHOLE basket ONLY on +profit_target or basket_stop.

        NO trend-flip exit: like the clip, an open basket is held until it reaches
        the small profit target (or the hard safety stop). A trend cross does NOT
        close it (that would realize a red basket the strategy is meant to wait
        out); the new side only opens once the current basket has closed."""
        if not self.stack_immediately:
            return super().evaluate(ctx)     # classic adverse-move grid

        target = self._p("profit_target", "PROFIT_TARGET")
        stop = self._p("basket_stop", "BASKET_STOP")
        max_trades = self._p("max_trades", "MAX_TRADES")

        # 1) Exits first, on the open basket — target OR hard safety stop ONLY.
        if ctx.count and ctx.pnl >= target:
            return Decision.close("target")
        if ctx.count and ctx.pnl <= stop:
            return Decision.close("stop")

        # 2) Flat -> confirm the trend is steady, THEN open the first leg.
        if ctx.count == 0:
            direction = self.signal(ctx)
            if direction is None:
                self._confirm_dir = None
                self._confirm_n = 0
                return Decision.hold("waiting for a trend")
            # Count consecutive checks that agree; reset if the trend flips.
            if self._confirm_dir == direction:
                self._confirm_n += 1
            else:
                self._confirm_dir = direction
                self._confirm_n = 1
            need = max(1, int(getattr(self, "confirm_checks", 1) or 1))
            if self._confirm_n < need:
                return Decision.hold(
                    f"confirming {direction} trend {self._confirm_n}/{need}")
            # Entry WINDOW relative to the MA (both skipped under a manual
            # override, where you picked the side). `dist` = how far price is PAST
            # the MA in the trend direction (negative = on the wrong side).
            #   entry_buffer : minimum $ past the MA  -> don't open AT the crossover
            #                  (flip-trap).
            #   max_stretch  : maximum $ past the MA  -> don't open when price is
            #                  over-extended / exhausted (e.g. selling the very
            #                  bottom of a sharp drop), where it tends to snap back.
            buf = getattr(self, "entry_buffer", 0.0) or 0.0
            stretch = getattr(self, "max_stretch", 0.0) or 0.0
            override = getattr(ctx, "trend_override", None) in ("BUY", "SELL")
            if (buf or stretch) and not override:
                ma = ctx.ma(self._p("trend_ma_period", "TREND_MA_PERIOD"), 0)
                if ma is not None:
                    dist = (ctx.mid - ma) if direction == "BUY" else (ma - ctx.mid)
                    if buf and dist < buf:
                        return Decision.hold(
                            f"{direction} buffer: need ${buf:.1f} past MA "
                            f"({ma:.2f}); dist ${dist:.1f}")
                    if stretch and dist > stretch:
                        return Decision.hold(
                            f"{direction} over-extended: ${dist:.1f} past MA "
                            f"({ma:.2f}) > ${stretch:.0f} cap")
            return Decision.open(direction, self.lot_for(1))

        # 3) Basket open -> clear the confirmation (the next flat period re-confirms),
        #    keep the basket (no trend-flip close). Top up any legs a burst
        #    under-filled; otherwise just hold until target / stop.
        self._confirm_dir = None
        self._confirm_n = 0
        direction = ctx.direction
        if ctx.count < max_trades:
            return Decision.add(direction, self.lot_for(ctx.count + 1))

        return Decision.hold(f"holding {ctx.count} trades (waiting for target)")
