"""
Strategy 1 — "Grid Trend" (the ORIGINAL, unchanged)

WHAT IT DOES
  - Direction from a simple trend filter: price ABOVE the MA -> BUY, BELOW ->
    SELL. (Cross-only: it flips as soon as price crosses the MA. This is the
    exact behaviour the bot had from the start.)
  - Builds a grid: adds one LOT trade each time price moves GRID_STEP against
    the open basket, up to MAX_TRADES.
  - Closes the WHOLE basket at +PROFIT_TARGET (win) or BASKET_STOP (cut).

Strategy 2 (grid_trend_confirmed.py) is identical EXCEPT its entry also requires
the MA's slope to agree, to avoid counter-trend baskets. Keep this one as the
baseline to compare against.

CONFIG USED
  TREND_MA_PERIOD, GRID_STEP, MAX_TRADES, PROFIT_TARGET, BASKET_STOP,
  LOT (applied by the engine).
"""

from .base import Strategy, Decision


class GridTrend(Strategy):
    key = "grid_trend"
    name = "Grid Trend (v1)"
    description = ("Original: trend-filtered basket grid (price vs MA, cross-only); "
                  "+$ target and $ basket stop.")

    # Per-strategy parameter overrides. None = use the value from config.py.
    # A subclass can set any of these to change just that number (e.g. a
    # tighter stop) while inheriting everything else.
    profit_target = None
    basket_stop = None
    grid_step = None
    max_trades = None
    # Trend MA length (bars on config.TIMEFRAME). None = use config.TREND_MA_PERIOD.
    # Smaller = shorter/faster trend (e.g. 12 on M5 = 1h, 6 = 30m).
    trend_ma_period = None

    # Lot sizing. base_lot None = use config.LOT. lot_step = how much to add to
    # the lot for each deeper grid trade. None = use config.LOT_STEP (the Config
    # tab knob; 0.0 = flat). A subclass can pin its own progression (e.g. v4).
    base_lot = None
    lot_step = None

    def _p(self, attr, cfg_name):
        """Effective value of a tunable: the strategy's override, else config."""
        v = getattr(self, attr)
        return v if v is not None else getattr(self.config, cfg_name)

    def lot_for(self, trade_index):
        """Lot for the trade_index-th trade in the basket (1-based).

        Flat by default. With lot_step > 0 it grows: 1st = base, 2nd = base +
        step, 3rd = base + 2*step, ... (progressive / pyramiding grid).
        """
        base = self._p("base_lot", "LOT")
        step = self._p("lot_step", "LOT_STEP")
        return round(base + (trade_index - 1) * step, 2)

    def params(self):
        """Effective tunables for this strategy (used by the dashboard display)."""
        base = self._p("base_lot", "LOT")
        step = self._p("lot_step", "LOT_STEP")
        lot_display = (f"{base}+{step}/lvl" if step else base)
        return {
            "PROFIT_TARGET": self._p("profit_target", "PROFIT_TARGET"),
            "BASKET_STOP": self._p("basket_stop", "BASKET_STOP"),
            "GRID_STEP": self._p("grid_step", "GRID_STEP"),
            "MAX_TRADES": self._p("max_trades", "MAX_TRADES"),
            "TREND_MA_PERIOD": self._p("trend_ma_period", "TREND_MA_PERIOD"),
            "LOT": lot_display,
        }

    def signal(self, ctx):
        """Direction a fresh basket would open now: price vs MA (cross-only)."""
        override = getattr(ctx, "trend_override", None)
        if override in ("BUY", "SELL"):
            return override      # manual trend from the dashboard wins
        ma = ctx.ma(self._p("trend_ma_period", "TREND_MA_PERIOD"), 0)
        if ma is None:
            return None
        return "BUY" if ctx.mid > ma else "SELL"

    def evaluate(self, ctx):
        target = self._p("profit_target", "PROFIT_TARGET")
        stop = self._p("basket_stop", "BASKET_STOP")
        grid = self._p("grid_step", "GRID_STEP")
        max_trades = self._p("max_trades", "MAX_TRADES")

        # 1) Exits (checked first, on the open basket).
        if ctx.count and ctx.pnl >= target:
            return Decision.close("target")
        if ctx.count and ctx.pnl <= stop:
            return Decision.close("stop")

        # 2) No basket open -> open the first trade if the trend is confirmed.
        if ctx.count == 0:
            direction = self.signal(ctx)
            if direction is None:
                return Decision.hold("no confirmed trend")
            return Decision.open(direction, self.lot_for(1))

        # 3) Basket open -> add a grid level if price moved `grid` against it.
        direction = ctx.direction
        anchor = ctx.worst_entry(direction)
        if ctx.count < max_trades and anchor is not None:
            moved_against = (
                (direction == "BUY" and ctx.mid <= anchor - grid) or
                (direction == "SELL" and ctx.mid >= anchor + grid)
            )
            if moved_against:
                # the (count+1)-th trade -> its lot from the sizing scheme
                return Decision.add(direction, self.lot_for(ctx.count + 1))

        return Decision.hold(f"holding {ctx.count} trades")
