"""
strategies/range_scalp_base.py — shared base for the two RANGE-SCALP strategies.

NOT registered (like grid_trend.py / entry_guards.py) — it is the common machinery
that both range-scalp versions inherit. The two registered versions differ ONLY in
how they set the TREND (direction); everything about the range itself is here.

THE RANGE (auto-adjusting band)
  A band of width `range_width` ($20 -> +/- $10) centred on `_range_center`:
      lower = center - width/2        upper = center + width/2
  While price is INSIDE the band the strategy scalps a basket (burst-stack same-
  direction 0.01 lots, close the whole basket at the small +$ target, reopen) —
  exactly the Grid Basket Scalp behaviour.

BREAK = THE STOP + AUTO RE-RANGE (the "buffer adjusts automatically")
  The moment price breaks a limit (upper or lower, plus optional `break_buffer`):
    1. the open basket is CLOSED immediately — the break IS the stop loss (no
       arbitrary -$ cap; a wide catastrophe net is kept only as a backstop and a
       $ stop can still be added live from the dashboard);
    2. the band RE-CENTERS on the breakout point, 50% above / 50% below — so the
       range follows price automatically instead of sitting where it started;
    3. the new basket then opens in the current trend direction.
  So in a trend the band keeps stepping the trend's way; in chop it oscillates and
  the basket scalps the small target repeatedly.

WHAT SUBCLASSES SET
  `_range_direction(ctx)` -> 'BUY' | 'SELL' | None : the trend the next basket
  opens in. The two versions:
    - GridRangeScalpBreak : direction = whichever edge last broke (pure breakout).
    - GridRangeScalpMa    : direction = the MA6 trend (price vs the 30-min MA,
                            the same trend Plain Scalp / Layered use).

HONEST NOTE (backtested 2026-11-03): on gold M5 neither version has an EDGE — the
pure-breakout version loses on an intrabar (high/low) test because gold whips
through the levels (continuation ~= a coin flip), and the MA6 version is Plain
Scalp plus a sit-out/range-stop filter (less trading, same no-edge). Built for
live experimentation; not profit engines. Demo only, fixed 0.01 lot.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class RangeScalpBase(GridBasketScalp):
    # --- the range (auto-adjusting band) ---
    range_width = 20.0      # full $ width of the scalp band ($20 -> center +/- $10)
    break_buffer = 0.0      # extra $ past an edge before a break counts (0 = at the edge)

    # The RANGE BREAK is the stop, so no fixed-$ basket stop by default: set very wide
    # so only a break (or a catastrophe) closes the basket. A $ net can still be added
    # live from the dashboard basket-stop control. (Same philosophy as the flip strategy.)
    basket_stop = -1e9

    def __init__(self, config):
        super().__init__(config)
        self._range_center = None    # band centre; set on the first tick, re-set on a break
        self._last_break_dir = None  # 'BUY' if the last break was up, 'SELL' if down
        self._breaking = False       # latch while an open basket is being flattened on a break

    # -- direction: overridden per version ----------------------------------
    def _range_direction(self, ctx):
        """Trend a fresh basket opens in now ('BUY'/'SELL'/None). Subclass sets this."""
        raise NotImplementedError

    def signal(self, ctx):
        """Dashboard trend + the direction GridBasketScalp opens in. A manual override
        from the dashboard still wins; otherwise the version's trend rule decides."""
        override = getattr(ctx, "trend_override", None)
        if override in ("BUY", "SELL"):
            return override
        return self._range_direction(ctx)

    # -- range helpers ------------------------------------------------------
    def _edges(self):
        half = float(self.range_width) / 2.0
        return self._range_center - half, self._range_center + half

    def ui_state(self, ctx=None):
        """Live band for the dashboard (low / high / center / last-break side)."""
        if self._range_center is None:
            return {"range_active": False}
        lo, hi = self._edges()
        return {
            "range_active": True,
            "range_low": round(lo, 2),
            "range_high": round(hi, 2),
            "range_center": round(self._range_center, 2),
            "range_width": round(float(self.range_width), 2),
            "range_dir": self._last_break_dir,
        }

    # -- main loop ----------------------------------------------------------
    def evaluate(self, ctx):
        # Establish the band on the first tick (centre on the current price).
        if self._range_center is None:
            self._range_center = ctx.mid

        lo, hi = self._edges()
        buf = float(self.break_buffer or 0.0)

        # BREAK = the stop. Close the basket, then RE-RANGE 50/50 at the breakout
        # point (the band follows price automatically). Latched so a close that
        # takes a few ticks to fill doesn't re-center repeatedly.
        if not self._breaking:
            broke = None
            if ctx.mid >= hi + buf:
                broke = "BUY"
            elif ctx.mid <= lo - buf:
                broke = "SELL"
            if broke:
                self._last_break_dir = broke          # trend for the breakout version
                self._range_center = ctx.mid          # 50/50 re-range at the breakout
                if ctx.count:                         # close the open basket = the stop
                    self._breaking = True
                    self._confirm_dir = None          # make the next open re-confirm fresh
                    self._confirm_n = 0
                    return Decision.close(f"range break {'up' if broke=='BUY' else 'down'}")
                # flat already: just re-ranged; fall through and open in the new band
        else:
            if ctx.count:                             # keep flattening stragglers
                return Decision.close("range break")
            self._breaking = False                    # basket flat -> resume scalping

        # Inside the band (or freshly re-ranged & flat): hand off to the normal
        # Grid Basket Scalp logic, which opens/stacks/targets using signal() for
        # the direction (overridden per version).
        return super().evaluate(ctx)
