"""
Strategy — "DI Live Cross (DMI)"

The CHART-FAITHFUL sibling of "DI Trend Scalp (DMI)". The side is simply WHICH DI
line is on top, read on the LIVE (still-forming) bar — exactly what the eye sees on
the BeikabuOyaji DMI the user charts, with no lag and no smoothing:

  gap = DI+ (green) - DI- (red), computed on the FORMING bar (repaints each tick):
    gap > 0  (green above red)  -> BUY
    gap < 0  (red above green)   -> SELL

FLIP + REVERSE (the point of this strategy):
  The instant the lines CROSS (gap changes sign), an open basket is CLOSED (reason
  'flip') and — because new_basket_delay = 0 — a new basket opens on the OTHER side
  the next cycle. So it closes and immediately starts scalping the flipped direction.
  The flip is NEVER gated by ADX, so a cross ALWAYS closes the basket — there is no
  "ADX dropped below the gate, so it just held the losing basket" blind spot (the
  hole that bit DI Trend Scalp on the live −$80 basket).

TWO differences from DI Trend Scalp that make it match the chart:
  1. LIVE forming bar, not completed bars  -> kills the up-to-one-bar (≈5-min) lag.
  2. Raw line CROSS (gap sign), not a 3-bar gap slope -> flips exactly at the cross.

TURN FLIP (DISCROSS_TURN_FLIP, default ON) — the earlier, more responsive trigger:
  The side is (which DI line is on TOP) × (is that LEADING line rising or falling),
  measured over DISCROSS_TURN_BARS bars:
      red on top & rising   -> SELL        green on top & rising -> BUY
      red on top & FALLING  -> flip to BUY  green on top & FALLING -> flip to SELL
  So when the leading line PEAKS and rolls over, it flips the basket IMMEDIATELY —
  even before the lines cross (red can still be above green). This catches the top/
  bottom of the move, not the late crossover. Turn it OFF for pure cross-only flips
  (side = whichever line is simply on top).

OPTIONAL ADX FILTER (default OFF): with DISCROSS_USE_ADX on, a NEW basket only opens
while ADX(DISCROSS_DI_PERIOD) > DISCROSS_ADX_MIN (keeps it out of dead chop). It
gates OPENS only — never the flip-close.

HONEST CAVEAT — this is damage control, not an edge:
  The live bar REPAINTS. In real time the lines can cross and un-cross WITHIN one
  forming bar, so this WILL whipsaw — every flip closes + reopens and pays spread.
  The chart only looks clean in hindsight (you see finished candles). It is a
  negative-skew basket scalp (backtest PF ~0.8); matching the chart does not make it
  profitable. No hard stop is baked in (basket_stop effectively off), so the engine's
  LIVE basket-stop setting is in full control — set a $ stop there to bound a
  whipsaw day. Backtest note: the sim has no forming bar, so _live_side falls back to
  COMPLETED bars — the backtest exercises the cross logic but CANNOT reproduce the
  intrabar repaint (that needs tick replay). Demo first.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class DiCrossScalp(GridBasketScalp):
    key = "di_cross_scalp"
    name = "DI Live Cross (DMI)"
    adx_min = 0                      # shared ADX entry filter OFF; we run our OWN optional one
    basket_stop = -1e9              # NO baked-in hard stop (engine's live stop controls it)
    new_basket_delay = 0.0           # reverse immediately after a flip-close
    confirm_checks = 1               # open the new side without a long wait
    description = ("Chart-faithful DI scalper on the LIVE forming bar: side = which "
                   "DMI line is on top AND which way that leading line is turning. It "
                   "flips + reverses on a line CROSS and (default on) the moment the "
                   "leading line PEAKS/rolls over — before any cross. Optional ADX "
                   "filter (default off). Repaints -> whipsaws; demo only.")

    # ---- config-driven knobs (dashboard-editable, read live) ----
    def _tf(self):         return str(getattr(self.config, "DISCROSS_TF", "M5") or "M5").strip().upper()
    def _di_period(self):  return max(2, int(getattr(self.config, "DISCROSS_DI_PERIOD", 14) or 14))
    def _use_adx(self):    return bool(getattr(self.config, "DISCROSS_USE_ADX", False))
    def _adx_min(self):    return float(getattr(self.config, "DISCROSS_ADX_MIN", 20.0) or 0.0)
    def _turn_flip(self):  return bool(getattr(self.config, "DISCROSS_TURN_FLIP", True))
    def _turn_bars(self):  return max(1, int(getattr(self.config, "DISCROSS_TURN_BARS", 2) or 2))
    def _converge(self):   return bool(getattr(self.config, "DISCROSS_CONFIRM_CONVERGE", False))

    def _need(self):
        """Bars to fetch for a settled Wilder DI read (same window as base._dmi),
        plus the turn-slope lookback so we can also read the line a few bars back."""
        return max(self._di_period() * 6, 60) + self._turn_bars() + 2

    def _live_side(self, ctx):
        """The side the chart implies RIGHT NOW, read on the LIVE forming bar (falls
        back to COMPLETED bars when there's no forming bar, e.g. backtest).

        TURN_FLIP off -> pure cross: BUY if DI+ is on top, SELL if DI- is on top.
        TURN_FLIP on  -> (which line is on top) × (is that leading line rising or
        falling over TURN_BARS): red on top & falling -> BUY, green on top & falling
        -> SELL. So it flips the instant the leading line peaks/troughs, before any
        cross. None only while warming up."""
        bars = ctx.live_bars_at(self._tf(), self._need())
        if not bars:
            bars = ctx.bars_at(self._tf(), self._need())     # backtest / no live bar
        dip, dim, gap = self._dmi_gap_from_bars(bars, self._di_period())
        if gap is None:
            return None
        cross_side = "BUY" if gap > 0 else ("SELL" if gap < 0 else None)
        if not self._turn_flip():
            return cross_side
        k = self._turn_bars()
        past = self._dmi_gap_from_bars(bars[:-k] if k < len(bars) else None,
                                       self._di_period())
        pdip, pdim, _pg = past
        if pdip is None:
            return cross_side                                # not enough history -> cross only
        green_slope = dip - pdip                             # DI+ (green) own slope
        red_slope = dim - pdim                               # DI- (red) own slope
        converge = self._converge()
        if dip >= dim:                                       # GREEN (DI+) on top -> a BUY regime
            if green_slope >= 0:
                return "BUY"                                 # leader still rising -> hold BUY
            # green (leader) falling -> flip to SELL. With convergence on, only flip if
            # the RED line is also turning UP toward green (a real pinch), else hold.
            if converge and red_slope <= 0:
                return "BUY"                                 # bottom line not converging -> no flip
            return "SELL"
        else:                                                # RED (DI-) on top -> a SELL regime
            if red_slope >= 0:
                return "SELL"                                # leader still rising -> hold SELL
            # red (leader) falling -> flip to BUY. With convergence on, only flip if the
            # GREEN line is also turning UP toward red, else hold the SELL.
            if converge and green_slope <= 0:
                return "SELL"                                # bottom line not converging -> no flip
            return "BUY"

    def signal(self, ctx):
        """Side for a NEW basket = which line is on top now. The optional ADX filter
        (default off) blocks OPENS in chop — it never blocks the flip-close."""
        side = self._live_side(ctx)
        if side is None:
            return None
        if self._use_adx():
            adx = self._dmi_adx(ctx, self._tf(), self._di_period())
            if adx is None or adx < self._adx_min():
                return None
        return side

    def evaluate(self, ctx):
        # FLIP + REVERSE: if the lines have crossed AGAINST the open basket, close it
        # now (reason 'flip'); the next cycle reopens on the new side (delay 0). This
        # is NEVER gated by ADX, so a cross always closes the basket.
        if ctx.count:
            side = self._live_side(ctx)
            if side is not None and side != ctx.direction:
                return Decision.close("flip")
        return super().evaluate(ctx)

    def params(self):
        p = super().params()
        p["TREND"] = f"DMI DI — LIVE bar ({self._tf()}, p{self._di_period()})"
        p["FLIP_ON"] = (f"cross + leading-line turn (sensitivity {self._turn_bars()} candles)"
                        if self._turn_flip() else "cross only (which line on top)")
        if self._turn_flip() and self._converge():
            p["TURN_CONFIRM"] = "both lines converging"
        p["ADX_GATE"] = (f">{self._adx_min():.0f} (opens only)" if self._use_adx() else "off")
        p["ON_FLIP"] = "close + reverse"
        return p
