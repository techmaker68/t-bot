"""
Strategy — "Grid Basket Scalp — Layered + Swing + Trend-Flip exit"

Built ON TOP of the Layered + Swing Guard strategy. It keeps the swing-room entry
guard (no fading the wrong extreme) and adds a TREND-FLIP EXIT in place of relying
on a fixed-$ catastrophe stop:

  * Instead of "close the basket at -$20 / -$50" (an arbitrary number), CLOSE THE
    WHOLE BASKET when the medium-term trend FLIPS against it — the same idea as the
    MA-Cross strategy's flip-close. The trend is a fast/slow MA cross (flip_fast /
    flip_slow on config.TIMEFRAME): a BUY basket closes when the fast MA drops below
    the slow MA (trend turned down), a SELL basket closes when it crosses up.
  * A small `flip_confirm` (consecutive checks the flip must hold) stops a one-bar
    blip from whipsawing the basket out.
  * A WIDE `basket_stop` is kept only as a last-ditch catastrophe net (no-stop blew
    up to -$6498 in testing); the TREND FLIP is the real exit and should fire first.

The flip also ENDS any recovery episode cleanly — so a parked basket that is waiting
to recover is cut once the trend confirms against it, instead of being held forever.

Everything else (basket machinery, recovery, trailing, swing guard, persistence) is
inherited from GridBasketScalpLayeredSwing; isolated to this key, no other strategy
is affected. Demo only, fixed 0.01 lot.

CONFIG (class attrs)
  close_on_flip (on/off), flip_fast / flip_slow (the MA-cross trend), flip_confirm
  (anti-whipsaw), swing_room_atr (inherited guard), basket_stop (wide catastrophe net),
  plus all inherited layered knobs.
"""

from .grid_basket_scalp_layered_swing import GridBasketScalpLayeredSwing
from .base import Decision


class GridBasketScalpLayeredSwingFlip(GridBasketScalpLayeredSwing):
    key = "grid_basket_scalp_layered_swing_flip"
    name = "Grid Basket Scalp — Layered + Swing + Trend-Flip exit"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.98->1.09 PF, 2/4 quarters)
    description = ("Layered + swing guard, but the basket's hard exit is a TREND FLIP "
                  "(fast/slow MA cross turns against it) instead of a fixed-$ stop — "
                  "cut when the trend reverses, not at an arbitrary number. Wide "
                  "catastrophe net kept as backstop. Demo only.")

    # --- TREND-FLIP EXIT (replaces the fixed-$ hard stop as the primary exit) ---
    close_on_flip = True
    flip_fast = 22             # fast MA of the flip trend (on config.TIMEFRAME)
    flip_slow = 38             # slow MA; fast ABOVE slow = up-trend, below = down
    flip_confirm = 2           # consecutive checks the opposite trend must hold before
                               # closing. Backtest (45k M5): 1-2 best — confirm 1 =
                               # fewest stuck baskets (7.1%) & lowest bad days (41%),
                               # confirm 2 = best REAL PF (0.39) & $25/day hit (11%).
                               # 5 is too slow. Lower = more responsive / more whipsaw.

    # NO dollar hard stop — the TREND FLIP is the SOLE exit (user's choice). Set very
    # wide so it effectively never fires: a basket closes when the trend REVERSES, not
    # at a dollar number. The recovery parking (recovery_trigger, inherited) still
    # holds a stuck basket and scalps it until the trend flips.
    #   Trade-off (honest): the flip catches SUSTAINED adverse moves (the MA cross
    #   eventually flips and closes), so it bounds the slow bleed. What it canNOT catch
    #   is a FAST news spike that moves against the basket before the MA crosses —
    #   without a $ cap the worst basket is uncapped (backtest worst ~-$548 on a wide
    #   net; a true news gap could be worse). No soft stop catches a spike anyway, but
    #   be aware. You can still add a $ stop live from the dashboard basket-stop control.
    basket_stop = -1e9

    def __init__(self, config):
        super().__init__(config)
        self._flip_dir = None      # opposite direction currently being confirmed
        self._flip_n = 0           # consecutive checks it has read opposite

    def signal(self, ctx):
        """Open-direction = the SAME fast/slow MA cross the flip exit uses (like the
        MA-Cross strategy), so a basket is opened AND closed by ONE consistent trend.
        This fixes the instant-close bug: when the open used price-vs-MA while the flip
        used the fast/slow cross, the two could DISAGREE and the basket was flip-closed
        the moment it opened (every basket a tiny 'trend flip' loss). Override wins."""
        override = getattr(ctx, "trend_override", None)
        if override in ("BUY", "SELL"):
            return override
        fast = ctx.ma(int(self.flip_fast), 0)
        slow = ctx.ma(int(self.flip_slow), 0)
        if fast is None or slow is None:
            return None
        if fast > slow:
            return "BUY"
        if fast < slow:
            return "SELL"
        return None

    def evaluate(self, ctx):
        """Trend-flip exit FIRST: if a basket is open and the fast/slow trend has
        flipped to the OPPOSITE side (confirmed for flip_confirm checks), close the
        WHOLE basket (ending any recovery) — then defer to the inherited logic."""
        if ctx.count and getattr(self, "close_on_flip", True):
            trend = self.signal(ctx)              # SAME trend that opened the basket
            opposite = {"BUY": "SELL", "SELL": "BUY"}.get(ctx.direction)
            if trend is not None and opposite is not None and trend == opposite:
                if self._flip_dir == trend:
                    self._flip_n += 1
                else:
                    self._flip_dir = trend
                    self._flip_n = 1
                need = max(1, int(getattr(self, "flip_confirm", 1) or 1))
                if self._flip_n >= need:
                    self._flip_dir = None
                    self._flip_n = 0
                    if getattr(self, "_in_recovery", False):
                        self._reset_recovery()      # end the episode cleanly on a flip
                    return Decision.close("trend flip")
            else:
                self._flip_dir = None               # trend agrees again -> reset count
                self._flip_n = 0
        return super().evaluate(ctx)
