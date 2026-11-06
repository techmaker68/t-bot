"""
Strategy — "Grid Basket Scalp — MA210 (slow-trend, tuned)"

Like the original GridBasketScalp (burst-open a basket of same-side 0.01 lots,
close the WHOLE basket at a small +$ target or the hard safety stop, NO trend-flip
exit, NO recovery) EXCEPT the trend MA is 210 bars. (MA200 now adds the layered
recovery; this MA210 deliberately does NOT — it stays the plain basket scalper.)

WHY 210
  A period sweep on gold M5 (see the session research) found 210 was the sweet
  spot for this basket scalper: it was the only setting that came out PROFITABLE
  on the full ~26-day window and it led in every robustness sub-window, cutting
  the bad-regime bleed the most. 200 is close behind; the 205-215 band is all
  good, with 210 the centre. On M5 that MA210 is ~210 x 5m = ~17.5 HOURS of
  average price, so it only opens WITH the dominant/macro trend, not on fast chop.

HONEST CAVEAT (unchanged from the MA200 variant)
  Still regime-dependent, not a guaranteed winner. The edge is small and the
  backtest opens 1 leg/bar (not the real 6-leg burst) on M5 bars (not ticks), so
  the dollar figures are indicative and the relative ranking (210 best) is the
  reliable part. The basket_stop safety still does the heavy lifting. Demo only,
  fixed 0.01 lot.

EVERYTHING ELSE IS INHERITED from GridBasketScalp:
  burst_open, max_trades, profit_target, basket_stop, confirm_checks,
  new_basket_delay, entry_buffer, max_stretch, and the no-flip-exit evaluate().
  Only `trend_ma_period` and the id/name differ. (This inherits GridBasketScalp
  DIRECTLY — not via the MA200 variant — so it keeps the plain no-recovery
  behaviour even though MA200 now carries the layered recovery.)
"""

from .grid_basket_scalp import GridBasketScalp


class GridBasketScalpMA210(GridBasketScalp):
    key = "grid_basket_scalp_ma210"
    name = "Grid Basket Scalp — MA210"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.96->0.98, less bleed)
    description = ("Same burst-basket scalper as the MA200 variant but the trend "
                  "comes from a 210-bar MA (the sweet spot from the gold M5 sweep: "
                  "only profitable setting on the full window, best across "
                  "robustness slices). Closes at +$ target / safety stop, no "
                  "flip-exit. Demo only.")

    # THE ONLY CHANGE vs the MA200 variant: 200 -> 210 bars on config.TIMEFRAME.
    trend_ma_period = 210
