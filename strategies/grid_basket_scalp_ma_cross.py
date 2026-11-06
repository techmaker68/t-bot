"""
Strategy — "Grid Basket Scalp — MA Cross (fast/slow)"

Built ON TOP of the Layered Recovery strategy (park-at-loss + recovery scalps +
trailing): the basket machinery, entry guards, parking, recovery and persistence
are all inherited UNCHANGED. The ONE change is the DIRECTION SIGNAL.

THE SIGNAL (clean-room, the classic two-MA crossover)
  Every other strategy of ours picks a side from PRICE vs a SINGLE moving average
  (price above the MA = BUY, below = SELL). This one instead compares TWO moving
  averages to each other — the public "fast/slow MA cross" every charting package
  ships and countless free EAs use:
    * FAST MA (default 22) ABOVE SLOW MA (default 38)  -> BUY regime  -> scalp long
    * FAST MA        BELOW SLOW MA                      -> SELL regime -> scalp short
  Both MAs are simple averages of closes on config.TIMEFRAME. We use the regime
  STATE (fast vs slow right now), not a one-shot cross event: whenever we are flat
  and in a BUY regime we open/scalp long baskets, and vice-versa — exactly
  "whenever there's a signal we start scalping in that direction".

WHY IT BEHAVES DIFFERENTLY
  Price-vs-one-MA flips the instant price pokes across the line, so it chops in and
  out at the MA. Fast-vs-slow needs the SHORT average to actually overtake the LONG
  average, which lags more and flips LESS — so this opens fewer, later, more
  trend-committed baskets and sits flat while the two MAs are tangled (ranging).
  Same scalping engine, a calmer and more selective trend gate. The inherited
  confirm_checks still requires the regime to read steady before the burst fires.

TREND-FLIP EXIT (the one behaviour change to the engine, this strategy only)
  Every other basket strategy HOLDS an open basket until it hits +target / the
  catastrophe stop / recovery — a trend cross never closes it. This one, like the
  source EA, CLOSES THE WHOLE BASKET when the MA regime flips to the opposite side
  (confirmed for `flip_confirm` checks so a one-bar blip doesn't whipsaw us out),
  then the next flat tick opens the other direction. This caps how long a losing
  basket is held — but in a chop where the two MAs cross back and forth it realises
  many small losses right at the cross (whipsaw), so it is a trade-off, not a free
  win. Toggle with `close_on_flip`. It also ends any recovery episode cleanly.

PERIOD / TIMEFRAME NOTE
  The free EA this mirrors ran 22/38 on M1 (minute-fast). Here the periods are on
  config.TIMEFRAME (M5 in backtests), so 22/38 = ~1.8h / ~3.2h — a slower regime
  than the EA's. Tune fast_ma_period / slow_ma_period to taste; fast MUST be < slow.

Everything else is inherited from GridBasketScalpLayered and isolated to this key;
no other strategy is affected. Demo only, fixed 0.01 lot.

CONFIG (class attrs)
  fast_ma_period, slow_ma_period, plus all inherited layered knobs
  (recovery_trigger, recovery_legs, trail_*, basket_stop, max_trades, profit_target,
  require_room, use_rsi, confirm_checks).
"""

from .grid_basket_scalp_layered import GridBasketScalpLayered
from .base import Decision


class GridBasketScalpMaCross(GridBasketScalpLayered):
    key = "grid_basket_scalp_ma_cross"
    name = "Grid Basket Scalp — MA Cross (fast/slow)"
    adx_min = 0   # ADX entry filter OFF (backtest: dead flat 0.85-0.90 at every threshold)
    description = ("Layered Recovery, but the direction comes from a fast/slow MA "
                  "crossover (fast above slow = long, below = short) instead of "
                  "price vs a single MA. Lags more, flips less, opens fewer and more "
                  "trend-committed baskets. Demo only.")

    # --- The two MAs that define the regime (simple averages of closes on
    # config.TIMEFRAME). CHANGE ME to trade more/less: closer periods = flips more
    # often (more baskets); wider gap = flips less (fewer, slower baskets).
    # fast MUST be < slow or the signal never makes sense.
    fast_ma_period = 22
    slow_ma_period = 38

    # --- Trend-flip exit (this strategy only) ---
    # True: close the WHOLE basket when the MA regime flips to the opposite side.
    # False: hold like the other strategies (target / stop / recovery only).
    close_on_flip = True
    # How many consecutive checks the OPPOSITE regime must read before we close, so
    # a single-bar blip across the MAs doesn't whipsaw us out. None -> use the same
    # confirm_checks the open uses (3). 1 = close on the first flipped check.
    flip_confirm = None

    def __init__(self, config):
        super().__init__(config)
        self._flip_dir = None        # opposite direction currently being confirmed
        self._flip_n = 0             # consecutive checks it has read opposite

    def signal(self, ctx):
        """Open-direction from the fast/slow MA regime. BUY when fast MA is above
        slow MA, SELL when below, None while they are equal (undefined). A manual
        dashboard override still wins."""
        override = getattr(ctx, "trend_override", None)
        if override in ("BUY", "SELL"):
            return override                       # manual trend from the dashboard wins
        fast = ctx.ma(int(self.fast_ma_period), 0)
        slow = ctx.ma(int(self.slow_ma_period), 0)
        if fast is None or slow is None:
            return None                           # not enough history yet -> stay flat
        if fast > slow:
            return "BUY"
        if fast < slow:
            return "SELL"
        return None                               # dead equal -> no signal

    def evaluate(self, ctx):
        """Trend-flip exit FIRST: if a basket is open and the MA regime has flipped
        to the opposite side (confirmed for `flip_confirm` checks), close the WHOLE
        basket (ending any recovery episode) so we never hold into a confirmed
        counter-trend. Otherwise defer to the inherited Layered logic unchanged."""
        if ctx.count and getattr(self, "close_on_flip", True):
            sig = self.signal(ctx)
            opposite = {"BUY": "SELL", "SELL": "BUY"}.get(ctx.direction)
            if sig is not None and opposite is not None and sig == opposite:
                if self._flip_dir == sig:
                    self._flip_n += 1
                else:
                    self._flip_dir = sig
                    self._flip_n = 1
                fc = self.flip_confirm
                need = int(fc if fc is not None else (getattr(self, "confirm_checks", 1) or 1))
                if self._flip_n >= max(1, need):
                    self._flip_dir = None
                    self._flip_n = 0
                    if getattr(self, "_in_recovery", False):
                        self._reset_recovery()    # end the episode cleanly on a flip
                    return Decision.close("trend flip")
            else:
                self._flip_dir = None             # regime agrees again -> reset the count
                self._flip_n = 0
        return super().evaluate(ctx)
