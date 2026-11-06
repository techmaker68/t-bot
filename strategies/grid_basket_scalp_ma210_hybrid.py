"""
Strategy — "Grid Basket Scalp — MA210 Hybrid (bar-entry + 1s stop)"

The MA210 basket scalper (GridBasketScalpMA210), run in the HYBRID DECISION
CADENCE that was the only design to survive live-faithful tick/second backtesting
(session research, 2026-11-06). MA210 was the single best performer in that test.

  * ENTRIES (open a basket / add a grid leg) are taken ONLY on the first engine
    cycle of each new M5 bar — NOT every ~1s loop. Letting entries fire every cycle
    makes the scalper stack a leg on every intra-bar wiggle and it collapses
    (per-tick-entry backtest PF ~0.60, -$2.3k over 14.5d). One entry decision per
    M5 bar keeps the basket from over-stacking.
  * EXITS (the +$ target and the safety stop) still run EVERY engine cycle (~1s),
    so risk control stays real-time.
  * Plus the ADX(14)>=30 and MACD(12,26,9) trend filters — the exact config the
    hybrid was measured with.

On 14.5 days of real XAUUSDm ticks replayed at the live 1-second cadence this was
the TOP survivor: PF ~2.07 / +$258 (per-tick stress test ~1.54 — the number is
granularity-sensitive). Still a THIN, negative-skew edge on a ~2-week window, worst
basket ~-$61 to -$80 (fast-bar overshoot past the stop). DEMO ONLY, fixed 0.01 lot.

Everything else (the 210-bar trend MA, burst, max_trades, profit_target,
basket_stop, the no-flip evaluate()) is inherited unchanged from
GridBasketScalpMA210. The hybrid cadence + MACD filter live in base.Strategy.decide().
"""

from .grid_basket_scalp_ma210 import GridBasketScalpMA210
from .grid_basket_scalp_hybrid import _HybridBurstMixin


class GridBasketScalpMA210Hybrid(_HybridBurstMixin, GridBasketScalpMA210):
    key = "grid_basket_scalp_ma210_hybrid"
    name = "Grid Basket Scalp — MA210 Hybrid (bar-entry + 1s stop)"
    description = ("MA210 basket scalper in the hybrid cadence: entries only at "
                  "M5 bar close (kills intra-bar over-stacking), stop/target still "
                  "checked every ~1s. Plus ADX(14)>=30 + MACD(12,26,9) trend "
                  "filters. The TOP survivor of live-faithful 1-second tick testing "
                  "(PF ~2.07 on 14.5d). Thin/negative-skew; demo only.")

    # HYBRID cadence + the filters it was measured with. (adx_min=30, trend_ma_period
    # =210 inherited from GridBasketScalpMA210; adx_min restated for clarity.)
    entries_on_new_bar_only = True
    entry_bar_tf            = "M5"
    adx_min                 = 30
    macd_filter             = True
