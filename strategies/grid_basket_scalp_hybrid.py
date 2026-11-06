"""
Strategy — "Grid Basket Scalp — Hybrid (bar-entry + 1s stop)"

The plain GridBasketScalp, run in the HYBRID DECISION CADENCE that was the only
design to survive live-faithful tick/second backtesting (session research,
2026-11-06):

  * ENTRIES (open a basket / add a grid leg) are taken ONLY on the first engine
    cycle of each new M5 bar — NOT every ~1s loop. This is the load-bearing rule:
    letting entries fire every cycle makes the scalper stack a leg on every
    intra-bar wiggle and it collapses (per-tick-entry backtest PF ~0.60, -$2.3k
    over 14.5d). One entry decision per M5 bar keeps the basket from over-stacking.
  * EXITS (the +$ target and the safety stop) still run EVERY engine cycle (~1s) —
    the engine already evaluates CLOSE every loop, so risk control stays real-time.
  * Plus the ADX(14)>=30 and MACD(12,26,9) trend filters — the exact config the
    hybrid was measured with (ADX = trade only when trending; MACD = only when
    momentum agrees with the basket direction).

On 14.5 days of real XAUUSDm ticks replayed at the live 1-second cadence this
scored PF ~1.61 / +$111 (vs the plain per-second scalper, which loses). Note the
per-tick stress test put it ~2.39 and the number is granularity-sensitive — it is
a THIN, negative-skew edge on a ~2-week window. DEMO ONLY, fixed 0.01 lot.

Everything else (burst, max_trades, profit_target, basket_stop, the MA6 trend, the
no-flip evaluate()) is inherited unchanged from GridBasketScalp. The hybrid cadence
and MACD filter live in the shared base.Strategy.decide() gate.
"""

from .grid_basket_scalp import GridBasketScalp


class _HybridBurstMixin:
    """burst_open (how many legs the engine opens AT ONCE on entry) tracks the live
    config.BASKET_BURST knob so the dashboard can tune it without a code change.
    max_trades stays at the inherited 6, so BASKET_BURST=1 opens one leg and lets the
    basket TRICKLE up to 6 (the config that backtested best); a higher value opens
    that many at once (backtested worse). A per-instance override (e.g. a backtest
    setattr) wins over the config knob."""
    _default_basket_burst = 1

    @property
    def burst_open(self):
        ov = self.__dict__.get("_burst_open_override")
        if ov is not None:
            return ov
        v = getattr(self.config, "BASKET_BURST", None)
        try:
            v = int(v)
        except (TypeError, ValueError):
            v = None
        return v if (v and v > 0) else int(self._default_basket_burst)

    @burst_open.setter
    def burst_open(self, value):
        self.__dict__["_burst_open_override"] = None if value is None else int(value)


class GridBasketScalpHybrid(_HybridBurstMixin, GridBasketScalp):
    key = "grid_basket_scalp_hybrid"
    name = "Grid Basket Scalp — Hybrid (bar-entry + 1s stop)"
    description = ("Plain basket scalper in the hybrid cadence: entries only at "
                  "M5 bar close (kills intra-bar over-stacking), stop/target still "
                  "checked every ~1s. Plus ADX(14)>=30 + MACD(12,26,9) trend "
                  "filters. The only design that survived live-faithful 1-second "
                  "tick testing (PF ~1.61 on 14.5d). Thin/negative-skew; demo only.")

    # HYBRID cadence + the filters it was measured with. (adx_min=30 is inherited
    # from GridBasketScalp; stated here so the behaviour is explicit in one place.)
    entries_on_new_bar_only = True
    entry_bar_tf            = "M5"
    adx_min                 = 30
    macd_filter             = True
