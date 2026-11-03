"""
strategies/range_scalp_v2_base.py — v2 base for the range-scalp strategies.

NOT registered. Same auto-adjusting band as v1 (RangeScalpBase), with TWO changes
the v1 versions do NOT have (v1 is kept exactly as-is):

1. ENTRY-ANCHORED BAND (the fix).
   v1 measured the break from a FIXED band center, so a basket that reopened off-
   center (after scalping a few +$ targets) could float far past half the range
   before price reached the band's far limit — e.g. a SELL basket sitting at -$81
   while price was still inside the upper limit. v2 RE-CENTERS the band on EACH new
   basket's entry, so the limits are always +/- half the range from THIS basket's
   entry. A move of half-the-range against it breaks and closes -> the loss on a
   break is BOUNDED to about (half_range x legs), every time.
       $20 range, 2 legs  -> break loss ~ $10 x 2 = ~-$20
       $20 range, 6 legs  -> break loss ~ $10 x 6 = ~-$60

2. DASHBOARD-CONFIGURABLE BURST (legs).
   The number of legs the basket bursts (and its max) comes from config.RANGE_BURST
   (editable live from the dashboard Config tab), defaulting to 6. Both
   burst_open and max_trades follow it, so changing it in the UI changes how many
   0.01 lots stack per basket — and therefore the bounded break loss above.

Everything else (band, break-stop, re-range, basket-scalp machinery, the per-version
trend source) is inherited unchanged. Demo only, fixed 0.01 lot.
"""

from .range_scalp_base import RangeScalpBase
from .base import Decision


class RangeScalpV2(RangeScalpBase):
    # Default legs when config.RANGE_BURST is unset/invalid. Default = 6 (the value
    # config.RANGE_BURST also ships with); lower it live from the dashboard if wanted.
    _default_burst = 6

    def _range_burst(self):
        """Legs per basket, from config.RANGE_BURST (dashboard-editable); fallback
        to _default_burst. Always a positive int."""
        v = getattr(self.config, "RANGE_BURST", None)
        try:
            v = int(v)
        except (TypeError, ValueError):
            v = None
        return v if (v and v > 0) else int(self._default_burst)

    # burst_open (engine reads this to open N legs at once) and max_trades (the cap)
    # both track the live config knob, so the dashboard controls the basket size.
    @property
    def burst_open(self):
        return self._range_burst()

    @property
    def max_trades(self):
        return self._range_burst()

    def evaluate(self, ctx):
        d = super().evaluate(ctx)
        # THE FIX: when a new basket opens, anchor the band to its entry so the break
        # is a bounded +/- half-range stop from THIS basket's entry (not from a band
        # center the basket may have drifted away from).
        if d.kind == Decision.OPEN:
            self._range_center = ctx.mid
        return d
