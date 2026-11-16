"""
Strategy — "DI Trend Scalp (DMI)"

A basket scalper whose TREND is set by the SLOPE of the DMI DI lines (the
BeikabuOyaji indicator the user charts): whichever line is RISING sets the side.

TREND (all on DISCALP_TF, default M5), gap = DI+ (green) - DI- (red):
  The gap SLOPE over the last DISCALP_SLOPE_BARS bars decides the side —
    gap RISING  (green pulling up / red falling)  -> BUY
    gap FALLING (red pulling up / green falling)   -> SELL
  gated by ADX > DISCALP_ADX_MIN (only when the market is actually trending).
  NOTE: it is the slope ("which line is going up"), NOT which line is higher — so a
  buy can start before green is even above red, the moment green turns up.

FLIP + REVERSE (the key behaviour):
  The trend is simply the current slope sign, so when the leading line TURNS OVER
  (green was rising, now falling -> red rising) the trend flips by itself. When that
  happens while a basket is open, the basket is CLOSED (reason 'flip') and — because
  new_basket_delay = 0 — a NEW basket opens in the FLIPPED direction on the next
  cycle. So it closes and immediately starts scalping the other way, and keeps
  scalping that side until the next turn. (ADX dropping below the gate does NOT close
  a basket; only an opposite slope does — the basket's own target/trail still manage it.)

The rest is the standard Grid-Basket-Scalp machinery (burst entry, grid adds, profit
target / trailing lock). ADX gate is done HERE (adx_min = 0 so the shared ADX entry
filter stays off). Demo only — a basket scalper's exit is negative-skew (small capped
win), so this TESTS the DI slope trend-setter; it is not a proven edge.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class DiTrendScalp(GridBasketScalp):
    key = "di_trend_scalp"
    name = "DI Trend Scalp (DMI)"
    adx_min = 0                      # we run our OWN ADX gate inside the trend read
    description = ("Basket scalper whose side is set by the SLOPE of the DMI DI lines "
                   "(whichever line is rising, ADX>20); when the leading line turns "
                   "over it closes the basket and reverses to scalp the other way. "
                   "The DMI slope version of the basket scalp. Demo only.")

    new_basket_delay = 0.0           # reverse immediately after a flip-close
    confirm_checks = 1               # open the new direction without a long wait

    # ---- config-driven knobs (dashboard-editable, read live) ----
    def _tf(self):         return str(getattr(self.config, "DISCALP_TF", "M5") or "M5").strip().upper()
    def _di_period(self):  return max(2, int(getattr(self.config, "DISCALP_DI_PERIOD", 14) or 14))
    def _adx_min(self):    return float(getattr(self.config, "DISCALP_ADX_MIN", 20.0) or 0.0)
    def _slope_bars(self): return max(1, int(getattr(self.config, "DISCALP_SLOPE_BARS", 3) or 3))

    def _trend_dir(self, ctx):
        """BUY if the DI gap is RISING over the lookback, SELL if FALLING, gated by
        ADX. None = flat slope / chop / warming up -> no side."""
        nb = self._slope_bars() + 1
        gaps = self._dmi_gaps(ctx, self._tf(), self._di_period(), nb)
        if gaps is None or len(gaps) < 2:
            return None
        adx = self._dmi_adx(ctx, self._tf(), self._di_period())
        if adx is None or adx < self._adx_min():
            return None
        slope = gaps[-1] - gaps[0]
        if slope > 0:
            return "BUY"
        if slope < 0:
            return "SELL"
        return None

    def signal(self, ctx):
        """Side for a NEW basket = the current DI slope trend."""
        return self._trend_dir(ctx)

    def evaluate(self, ctx):
        # Flip + reverse: if the DI slope has turned OPPOSITE to the open basket,
        # close it (reason 'flip'); the next cycle reopens on the new side (delay 0).
        if ctx.count:
            trend = self._trend_dir(ctx)
            if trend is not None and trend != ctx.direction:
                return Decision.close("flip")
        return super().evaluate(ctx)

    def params(self):
        p = super().params()
        p["TREND"] = f"DMI DI slope ({self._tf()}, p{self._di_period()}, {self._slope_bars()}-bar)"
        p["ADX_GATE"] = f">{self._adx_min():.0f}"
        p["ON_FLIP"] = "close + reverse"
        return p
