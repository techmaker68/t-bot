"""
Strategy — "Regime Router (auto-switch by market condition)"

A META-strategy: it does NOT trade directly. Each tick it CLASSIFIES the current
market into one of four regimes and DELEGATES the decision to the sub-strategy
mapped to that regime. So one instance adapts the whole basket-scalp family to the
market instead of you hand-picking a strategy.

THE ONE SAFETY RULE — switch only while FLAT
  A basket carries per-strategy state (recovery grouping, trailing peak, confirm
  counters). You cannot hand an open basket to a different manager mid-trade without
  orphaning that state. So the router re-detects and re-selects ONLY when ctx.count
  == 0 (flat). Once a basket is open it stays with the strategy that opened it until
  that basket closes; then the next flat tick re-evaluates the regime.

REGIME DETECTION (all from indicators we already compute, config.TIMEFRAME)
  * er   = Kaufman Efficiency Ratio (er_period): ~1 = clean trend, ~0 = chop.
  * vr   = ATR(atr_fast) / ATR(atr_slow): >1 = volatility EXPANDING vs its baseline.
  * ribbon = MA(rib_fast) vs MA(rib_mid) vs MA(rib_slow) stacked in order = a real
    directional trend (up or down), tangled = no trend.
  Priority (most dangerous first):
    1. vr >= vol_hi .......................... VOLATILE  (expansion / news-like burst)
    2. er >= trend_er AND ribbon stacked ..... TREND     (clean directional move)
    3. vr <= vol_lo .......................... QUIET     (dead, low volatility)
    4. otherwise ............................. RANGE     (choppy / sideways — default)

DEFAULT REGIME -> STRATEGY MAP (all M5-native, so the router is backtestable on M5;
override `regime_map` to taste — e.g. plug the M1 EMA-pullback for VOLATILE when you
run on M1 data):
    TREND    -> grid_basket_scalp_structure   (strict HH/HL, lowest drawdown)
    RANGE    -> grid_basket_scalp_layered      (park + harvest the oscillation)
    VOLATILE -> grid_basket_scalp_supertrend   (ATR-trend, rides expansion)
    QUIET    -> grid_basket_scalp              (small +$2 targets in gentle drift)

Unknown attributes (burst_open, ui_state, request_recovery_burst, params, trail_*,
etc.) are delegated to the ACTIVE sub-strategy via __getattr__, so the live engine
and dashboard see the right knobs for whatever is currently trading. Demo only.

NOTE: on a restart with a basket ALREADY open, the router can't know which
sub-strategy opened it, so it adopts the RANGE manager (layered — it has the richest
basket/recovery handling) until that basket closes. Fresh (flat) starts are exact.
"""

from .base import Strategy, Decision
from .grid_basket_scalp import GridBasketScalp
from .grid_basket_scalp_layered import GridBasketScalpLayered
from .grid_basket_scalp_structure import GridBasketScalpStructure
from .grid_basket_scalp_supertrend import GridBasketScalpSupertrend


class RegimeRouter(Strategy):
    key = "regime_router"
    name = "Regime Router (auto-switch)"
    description = ("Detects the market regime (trend / range / volatile / quiet) each "
                  "time it is flat and delegates to the matching basket strategy — "
                  "structure for trend, layered for range, supertrend for volatility, "
                  "plain scalp for quiet. Switches only between baskets. Demo only.")

    # classes the router can route to (key -> class), for lazy instantiation
    _ROUTE_CLASSES = {
        "grid_basket_scalp": GridBasketScalp,
        "grid_basket_scalp_layered": GridBasketScalpLayered,
        "grid_basket_scalp_structure": GridBasketScalpStructure,
        "grid_basket_scalp_supertrend": GridBasketScalpSupertrend,
    }

    # regime -> strategy key (override to re-wire). CHANGE ME to swap tools per regime.
    regime_map = {
        "TREND": "grid_basket_scalp_structure",
        "RANGE": "grid_basket_scalp_layered",
        "VOLATILE": "grid_basket_scalp_supertrend",
        "QUIET": "grid_basket_scalp",
    }
    default_regime = "RANGE"          # fallback when detection isn't ready / ambiguous

    # --- detector settings (all on config.TIMEFRAME) ---
    er_period = 20                    # Kaufman Efficiency Ratio lookback
    atr_fast = 14                     # recent volatility
    atr_slow = 100                    # baseline volatility
    vol_hi = 1.6                      # ATR ratio AT/above this = VOLATILE
    vol_lo = 0.6                      # ATR ratio AT/below this = QUIET
    trend_er = 0.45                   # ER AT/above this (+ ribbon) = TREND
    rib_fast = 20                     # EMA ribbon for trend confirmation
    rib_mid = 50
    rib_slow = 100

    def __init__(self, config):
        super().__init__(config)
        self._subs = {}               # key -> instantiated sub-strategy (lazy)
        self._active = None           # the sub-strategy currently in charge
        self._active_key = None
        self._regime = None           # last detected regime label
        self.log = getattr(self, "log", lambda _m: None)

    # ---------------------------------------------------------------- routing
    def _get_sub(self, key):
        """Lazily instantiate and cache a sub-strategy by key."""
        sub = self._subs.get(key)
        if sub is None:
            cls = self._ROUTE_CLASSES.get(key)
            if cls is None:                       # bad map entry -> safe default
                cls = self._ROUTE_CLASSES[self.regime_map[self.default_regime]]
                key = self.regime_map[self.default_regime]
            sub = cls(self.config)
            self._subs[key] = sub
        return sub

    def _detect(self, ctx):
        """Classify the current market. None inputs -> default_regime."""
        er = ctx.er(self.er_period)
        af = ctx.atr(self.atr_fast)
        asl = ctx.atr(self.atr_slow)
        if er is None or af is None or asl is None or asl <= 0:
            return self.default_regime
        vr = af / asl
        if vr >= self.vol_hi:
            return "VOLATILE"
        # ribbon stacked (either direction) = a real trend
        mf = ctx.ma(self.rib_fast, 0)
        mm = ctx.ma(self.rib_mid, 0)
        ms = ctx.ma(self.rib_slow, 0)
        stacked = (mf is not None and mm is not None and ms is not None and
                   (mf > mm > ms or mf < mm < ms))
        if er >= self.trend_er and stacked:
            return "TREND"
        if vr <= self.vol_lo:
            return "QUIET"
        return "RANGE"

    # ---------------------------------------------------------------- brain
    def evaluate(self, ctx):
        # Re-select ONLY when flat (never hand an open basket to a new manager).
        if ctx.count == 0:
            regime = self._detect(ctx)
            key = self.regime_map.get(regime) or self.regime_map[self.default_regime]
            if key != self._active_key:
                self.log(f"REGIME {regime} -> {key}")
            self._regime = regime
            self._active_key = key
            self._active = self._get_sub(key)
        if self._active is None:                  # restart mid-basket: adopt default
            self._active_key = self.regime_map[self.default_regime]
            self._active = self._get_sub(self._active_key)
            self._regime = self.default_regime
        # propagate the engine's logger to whoever is trading
        self._active.log = getattr(self, "log", lambda _m: None)
        return self._active.evaluate(ctx)

    def signal(self, ctx):
        """Direction for the dashboard: the ACTIVE sub-strategy's signal; when flat,
        the sub-strategy the current regime maps to."""
        ov = getattr(ctx, "trend_override", None)
        if ov in ("BUY", "SELL"):
            return ov
        if ctx.count == 0:
            sub = self._get_sub(self.regime_map.get(self._detect(ctx))
                                or self.regime_map[self.default_regime])
        else:
            sub = self._active or self._get_sub(self.regime_map[self.default_regime])
        try:
            return sub.signal(ctx)
        except Exception:
            return None

    def ui_state(self, ctx):
        """Expose the detected regime + active strategy to the dashboard, merged with
        whatever the active sub-strategy reports (e.g. layered's recovery breakdown)."""
        st = {"regime": self._regime, "active": self._active_key}
        sub = self._active
        if sub is not None and hasattr(sub, "ui_state"):
            try:
                st.update(sub.ui_state(ctx) or {})
            except Exception:
                pass
        return st

    def __getattr__(self, name):
        """Delegate unknown attributes (burst_open, new_basket_delay, trail_*,
        request_recovery_burst, params, ...) to the active sub-strategy so the engine
        reads the right knobs for whatever is currently trading. Only called for
        attributes not found normally; guarded against recursion during __init__."""
        if name.startswith("_") or name in ("config", "log"):
            raise AttributeError(name)
        active = self.__dict__.get("_active")
        if active is not None and hasattr(active, name):
            return getattr(active, name)
        raise AttributeError(name)
