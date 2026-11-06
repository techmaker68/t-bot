"""
Strategy — "Grid Basket Scalp — MA200 (slow-trend, WITH layered recovery)"

The slow-trend basket scalper WITH the layered recovery built in. It takes the
full layered recovery machinery (park a stuck basket + scalp a separate
same-direction recovery sub-basket, burst open/close, combined-net green exit,
trailing profit, hard leg cap, wide catastrophe stop, restart-safe state, the
dashboard recovery panel) and drives it off a slow SIMPLE MA200 instead of the
fast MA6.

WHAT THE TREND DOES
  - Direction = live price vs the simple MA200 on config.TIMEFRAME, cross-only:
    price ABOVE MA200 -> BUY, BELOW -> SELL.
  - On M5 that MA200 is ~200 x 5m = ~16.7 HOURS of average price (on M1 ~3.3h), so
    baskets open only with the big/macro direction and flip FAR less often than off
    the 30-min MA6 — fewer fakeout entries.

WHAT RECOVERY DOES (inherited from GridBasketScalpLayered)
  When a basket sinks to a big floating loss it is PARKED (held, no stop of its
  own) and a SEPARATE same-direction recovery sub-basket scalps small wins while
  it waits. The whole episode closes green when the COMBINED net (parked + recovery
  floating + banked scalps) reaches the target. Concurrent legs are capped and a
  WIDE combined catastrophe `basket_stop` is the last line. Demo only, 0.01 lot.

NOTE on entry_buffer / max_stretch: these are $-distances from the MA (0 = off by
default, inherited). Against a slow MA200 price sits much further from the line
than off MA6, so if you ever turn them on, scale them up accordingly.
"""

from .grid_basket_scalp_layered import GridBasketScalpLayered


class GridBasketScalpMA200(GridBasketScalpLayered):
    key = "grid_basket_scalp_ma200"
    name = "Grid Basket Scalp — MA200"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.92->0.96, less bleed)
    description = ("Slow-trend basket scalper (price vs 200-bar MA, cross-only) "
                  "WITH layered recovery: a stuck basket is parked while a separate "
                  "same-direction recovery sub-basket scalps small wins, closing the "
                  "whole episode green on combined net. Burst, caps and catastrophe "
                  "stop inherited. Demo only.")

    # Slow trend: 200-bar SMA on config.TIMEFRAME (~16.7h on M5). Everything else —
    # the entire layered recovery — is inherited from GridBasketScalpLayered.
    trend_ma_period = 200

    # ENTRY GUARDS: RSI only. The support/room ("don't short a new low") guard fights
    # a strong trend-follower — in a steady MA200 downtrend price makes new lows as it
    # continues, so vetoing them throws away the best trend entries (backtest: support
    # guard made MA200 much worse, RSI helped). So turn the support guard OFF here and
    # keep the RSI exhaustion filter (inherited use_rsi=True).
    require_room = False
