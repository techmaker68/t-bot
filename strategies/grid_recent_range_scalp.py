"""
Strategy — "Recent-Range Scalp — MA6 trend (demo)"

Marks the RECENT swing range on the chart = the highest high / lowest low of the
previous `range_bars` COMPLETED bars (default 10 M5 bars = last ~50 min). While
price is inside that range it opens a single 0.01-lot scalp in the MA6 trend
direction (BUY above the 6-period MA, SELL below), banks +profit_target, and
CLOSES the basket the moment price breaks the range (the break IS the stop). The
range used for a given basket is FROZEN at entry, so the stop levels don't drift
while the trade is open; the next basket re-reads a fresh recent range.

HONEST NOTE (read before running live)
  This was built on request to experiment on DEMO. In backtesting it does NOT have
  an edge: best tested config (this one: MA6, 10-bar range) tops out at PF ~0.98 —
  a small net LOSS. Gold's short-term moves are a random walk, so scalping a recent
  range is a coin flip, and the ~$0.24 spread paid on every scalp is never earned
  back by a +$2 capped winner. Sweeps over lookback (5/10/15), buffer (0-45%),
  direction (mean-revert/MA6), daily target and trailing never crossed PF 1. Keep
  the lot at 0.01 and treat this as a live-feel experiment, not a money-maker. The
  only structure in this project that backtests PF > 1 is the Trend Rider.

CONFIG (class attrs): range_bars, range_tf, profit_target, buffer_pct,
  trend_ma_period. BURST legs are dashboard-editable via config.RECENT_RANGE_BURST
  (default 1 = single leg = the best/safe config; MORE legs only amplify the loss —
  a break closes ALL legs together, so the loss scales with leg count).
"""

from .base import Strategy, Decision


class GridRecentRangeScalp(Strategy):
    key = "grid_recent_range_scalp"
    name = "Recent-Range Scalp — MA6 trend (demo)"
    adx_min = 35   # ADX(14)>=35 entry filter — THIS strategy's best config (backtest 1.11 PF, 3/4q; vs 1.04 @30)
    description = ("Trend-follow inside/out of the recent N-bar swing range (default "
                   "10 M5 bars): enter in the MA6 direction, cut LOSERS at the adverse "
                   "edge, ride the winner to +$20. Legs = RECENT_RANGE_BURST (default "
                   "1). DEMO only — backtests PF ~1.07 at 1 leg (thin, fragile edge; "
                   "recent quarter negative); more legs amplify the loss.")

    # --- range definition ---
    range_bars      = 10      # recent COMPLETED bars whose high/low form the range
    range_tf        = "M5"    # timeframe for those bars
    buffer_pct      = 0.0     # optional no-trade cushion each side (fraction of range)
    # --- scalp exit (fixed +$10 basket target; break = stop) ---
    use_trail       = False   # False = bank the basket at +profit_target; True = ride
                              #         the winner with a trailing lock instead
    profit_target   = 6.0    # fixed $ basket target to bank a scalp
    adverse_only    = True    # break cuts LOSERS only (BUY->lower edge, SELL->upper);
                              # the winner runs past the favorable edge to the target
    trail_arm       = 5.0     # (trailing mode only) arm the trail at this profit
    trail_giveback  = 2.0     # (trailing mode only) close on this giveback from peak
    trend_ma_period = 6       # MA period for the trend-direction filter
    _default_burst  = 1       # fallback when config.RECENT_RANGE_BURST is unset/invalid

    def __init__(self, config):
        super().__init__(config)
        self._hi = None       # frozen upper break level for the OPEN basket
        self._lo = None       # frozen lower break level for the OPEN basket
        self._peak = 0.0      # peak basket profit this round (for the trail)
        self._burst_override = None   # set this (e.g. backtest) to pin a value

    # -- burst legs: dashboard-editable via config.RECENT_RANGE_BURST (live), with a
    #    setter so backtest overrides (setattr) still pin a fixed value ------------
    @property
    def burst(self):
        if self._burst_override is not None:
            return self._burst_override
        v = getattr(self.config, "RECENT_RANGE_BURST", None)
        try:
            iv = int(v)
            if 1 <= iv <= 12:
                return iv
        except (TypeError, ValueError):
            pass
        return self._default_burst

    @burst.setter
    def burst(self, value):
        self._burst_override = value

    # -- recent swing range (the PREVIOUS range_bars completed bars; the current/
    #    forming bar is excluded so the range is a genuine prior high/low) --------
    def _recent_range(self, ctx):
        n = int(self.range_bars)
        bars = ctx.bars_at(self.range_tf, n + 1)      # ask for one extra...
        if not bars or len(bars) < n + 1:
            return None
        prev = bars[:-1]                              # ...and drop the most recent (current) bar
        H = max(b["high"] for b in prev)
        L = min(b["low"] for b in prev)
        return (H, L) if H > L else None

    def signal(self, ctx):
        """MA6 trend direction (also the dashboard's trend display)."""
        m = ctx.ma(int(self.trend_ma_period))
        if m is None:
            return None
        return "BUY" if ctx.mid > m else "SELL"

    def evaluate(self, ctx):
        price = ctx.mid

        if ctx.count:                                 # a basket is open
            if self._hi is None:                      # safety: no frozen range (e.g. after restart)
                return Decision.hold()
            # the break is the STOP — direction-aware so it cuts LOSERS only:
            # a BUY stops at the LOWER edge, a SELL at the UPPER edge. The winner is
            # let run PAST the favorable edge and closed by the target (or the trail).
            if self.adverse_only:
                hit = (price <= self._lo) if ctx.direction == "BUY" else (price >= self._hi)
            else:
                hit = (price >= self._hi or price <= self._lo)   # both edges (legacy)
            if hit:
                self._hi = self._lo = None
                self._peak = 0.0
                return Decision.close("range break")
            if self.use_trail:                         # ride the winner (best config)
                if ctx.pnl > self._peak:
                    self._peak = ctx.pnl
                if self._peak >= self.trail_arm and (self._peak - ctx.pnl) >= self.trail_giveback:
                    self._peak = 0.0
                    return Decision.close("trail")     # lock the ridden winner
            elif ctx.pnl >= self.profit_target:
                return Decision.close("target")        # fixed-cap mode: bank the scalp
            if ctx.count < self.burst and self._lo < price < self._hi:
                return Decision.add(ctx.direction, self.config.LOT)   # stack a burst leg
            return Decision.hold(f"scalp {ctx.direction} {ctx.pnl:+.1f} ({ctx.count}/{self.burst})")

        # flat -> open a scalp if price is inside the recent range
        rng = self._recent_range(ctx)
        if rng is None:
            return Decision.hold("no range")
        H, L = rng
        b = float(self.buffer_pct) * (H - L)
        hi, lo = H - b, L + b
        if not (lo < price < hi):
            return Decision.hold("outside range")
        direction = ctx.trend_override or self.signal(ctx)
        if direction is None:
            return Decision.hold("no trend")
        self._hi, self._lo = hi, lo                   # freeze the break levels for this basket
        self._peak = 0.0
        return Decision.open(direction, self.config.LOT)

    # dashboard range overlay (best-effort; only while a basket is open)
    def ui_state(self, ctx=None):
        if self._hi is None or self._lo is None:
            return {}
        return {"range_high": round(self._hi, 2),
                "range_low": round(self._lo, 2),
                "range_center": round((self._hi + self._lo) / 2.0, 2)}
