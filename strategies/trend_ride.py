"""
Strategy 12 — "Trend Ride"

Enter ONE trade in the confirmed trend direction and HOLD it until the trend
REVERSES, then close. No grid, no fixed profit target: the exit is the trend
flip itself, so winners run for as long as the trend lasts and a trade is cut
when the trend turns against it.

When the trend flips, the basket closes; the next loop opens a fresh trade in
the NEW direction (subject to the engine's new-basket delay) — i.e. it flips.

HOW IT DECIDES
  Direction comes from the same slope-confirmed trend as Strategy 2/7:
  price above a rising MA -> BUY, below a falling MA -> SELL, otherwise neutral.
  (A manual trend override from the dashboard still wins.)

HONEST CAVEAT
  Trend-following pays off only when trends persist: a few big wins, many small
  whipsaw losses in chop. The MA period is the key dial — shorter reacts faster
  but whipsaws more; longer rides bigger moves but gives back more at the turn.
  There is NO fixed stop by default (the reversal is the exit); set `hard_stop`
  to a negative dollar amount if you want a safety cap on a single trade.

CONFIG USED
  trend_ma_period (its own, default 12 = 1h), TREND_SLOPE_LOOKBACK, LOT.
  GRID_STEP / PROFIT_TARGET / BASKET_STOP are NOT used (no grid, no fixed target).
"""

from .base import Decision
from .grid_trend_confirmed import GridTrendConfirmed


class TrendRide(GridTrendConfirmed):
    key = "trend_ride"
    name = "Trend Ride (v12)"
    description = ("One position in the confirmed trend; holds with no target "
                  "until the trend reverses, then flips. No grid.")

    trend_ma_period = 12       # M5 x 12 = 1-hour trend (tunable: 6=30m, 50=4h)

    # True  = also close when the trend becomes unclear (price/slope disagree).
    # False = hold through neutral; only close on a genuine opposite flip.
    exit_on_neutral = False

    # Safety stop on the SINGLE open trade, in account dollars (must be negative).
    # This is a CATASTROPHE CAP, not the primary exit — the trend reversal is.
    # Keep it WIDER than normal trend drawdown so it doesn't cut winners early.
    # Rule of thumb by trend length: ~-6 for 30m, ~-10 for 1h, ~-18 for 4h.
    # Set to None to disable it entirely (reversal-only exit).
    hard_stop = None

    def __init__(self, config):
        super().__init__(config)
        if self.hard_stop is not None and self.hard_stop >= 0:
            raise ValueError("hard_stop must be negative (a loss) or None")

    def params(self):
        # Dashboard display: no grid, single position, exit is the trend flip.
        return {
            "PROFIT_TARGET": 0,                     # no fixed target
            "BASKET_STOP": self.hard_stop or 0,     # 0 = none; reversal is the exit
            "GRID_STEP": 0,                         # no grid
            "MAX_TRADES": 1,
            "TREND_MA_PERIOD": self._p("trend_ma_period", "TREND_MA_PERIOD"),
            "LOT": self._p("base_lot", "LOT"),
        }

    def evaluate(self, ctx):
        want = self.signal(ctx)   # BUY / SELL / None (respects manual override)

        # Flat -> open one trade if a trend is confirmed.
        if ctx.count == 0:
            if want in ("BUY", "SELL"):
                return Decision.open(want, self._p("base_lot", "LOT"))
            return Decision.hold("no confirmed trend")

        # Holding -> manage the single position.
        held = ctx.direction

        # Optional hard safety stop on the open trade.
        if self.hard_stop is not None and ctx.pnl <= self.hard_stop:
            return Decision.close("hard_stop")

        # Trend reversed to the opposite side -> close.
        # (Next loop the engine opens a fresh trade in the new direction = flip.)
        if want is not None and want != held:
            return Decision.close("trend_reversed")

        # Trend went unclear -> optionally close.
        if want is None and self.exit_on_neutral:
            return Decision.close("trend_lost")

        return Decision.hold(f"riding {held} / pnl ${ctx.pnl:.2f}")
