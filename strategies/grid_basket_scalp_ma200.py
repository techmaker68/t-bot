"""
Strategy — "Grid Basket Scalp — MA200 (video-style, slow-trend variant)"

Identical to GridBasketScalp (burst-open a basket of same-side 0.01 lots, close
the WHOLE basket at a small +$ target or the hard safety stop, NO trend-flip
exit) EXCEPT the trend direction comes from a MUCH slower MA200 instead of the
fast MA6. Kept as its own strategy so the original stays untouched — select it
with STRATEGY = "grid_basket_scalp_ma200" to compare results side by side.

WHAT CHANGES vs the MA6 version
  - Direction = live price vs the simple MA200 on config.TIMEFRAME (cross-only):
    price ABOVE MA200 -> BUY, BELOW -> SELL.
  - On M5 that MA200 is ~200 x 5m = ~16.7 HOURS of average price (on M1 it's
    ~3.3h). So the trend flips FAR less often than the 30-min MA6 — baskets open
    only with the big/macro direction, not every little swing.

WHY TRY IT
  The MA6 basket scalp flips on fast chop, so it opens baskets into short-lived
  moves that then reverse (the hidden floating-drawdown risk). A slow MA200 only
  takes the dominant side, so you open WITH the larger trend and against far
  fewer fakeouts. The trade-off: it trades less often, sits flat longer when
  price is near the slow line, and when the big trend finally turns you can still
  carry a basket against it until target / stop — the basket_stop safety still
  does the heavy lifting. Demo only, fixed 0.01 lot, no martingale.

EVERYTHING ELSE IS INHERITED
  burst_open, max_trades, profit_target, basket_stop, confirm_checks,
  new_basket_delay, entry_buffer, max_stretch, the no-flip-exit evaluate() — all
  come straight from GridBasketScalp. Only `trend_ma_period` and the id/name
  differ. NOTE: entry_buffer / max_stretch are $-distances from the MA; against a
  slow MA200 price sits much further from the line than off MA6, so if you ever
  turn them on, scale them up accordingly (they are 0 = off by default here, same
  as the parent).
"""

from .grid_basket_scalp import GridBasketScalp


class GridBasketScalpMA200(GridBasketScalp):
    key = "grid_basket_scalp_ma200"
    name = "Grid Basket Scalp — MA200"
    description = ("Same burst-basket scalper as Grid Basket Scalp but the trend "
                  "comes from a slow MA200 (price vs 200-bar MA, cross-only) "
                  "instead of the fast MA6 — opens only with the dominant trend, "
                  "far fewer flips. Closes the basket at +$ target / safety stop, "
                  "no flip-exit. Demo only.")

    # THE ONLY BEHAVIOURAL CHANGE: trend MA length 6 -> 200 bars on config.TIMEFRAME.
    # On M5 that's ~16.7h; on M1 ~3.3h. Everything else is inherited unchanged.
    trend_ma_period = 200
