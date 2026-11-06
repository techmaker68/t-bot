"""
Strategy — "Regime Router (auto-switch by market condition)"

A META-strategy: it does NOT trade directly. Each tick it CLASSIFIES the current
market into one of SEVEN regimes and DELEGATES the decision to the sub-strategy
mapped to that regime. So one instance adapts the whole basket-scalp family to the
market instead of you hand-picking a strategy.

THE ONE SAFETY RULE — switch only while FLAT
  A basket carries per-strategy state (recovery grouping, trailing peak, confirm
  counters). You cannot hand an open basket to a different manager mid-trade without
  orphaning that state. So the router re-detects and re-selects ONLY when ctx.count
  == 0 (flat). Once a basket is open it stays with the strategy that opened it until
  that basket closes; then the next flat tick re-evaluates the regime.

REGIME DETECTION (all from indicators we already compute, config.TIMEFRAME)
  * er  = Kaufman Efficiency Ratio (er_period): ~1 = clean trend, ~0 = chop.
  * vr  = ATR(atr_fast) / ATR(atr_slow): >1 = volatility EXPANDING vs its baseline.
  * stacked = MA(rib_fast) vs MA(rib_mid) vs MA(rib_slow) all in order (up or down)
    = a real directional trend; tangled = no trend.
  Classification (priority order, most dangerous first):
    1. vr >= vol_hi  &  stacked ............. VOLATILE_TREND  (directional expansion)
    2. vr >= vol_hi  & !stacked ............. VOLATILE_CHOP   (whippy expansion / news-ish)
    3. stacked & er >= strong_er ............ STRONG_TREND    (clean, strong trend)
    4. stacked & er >= trend_er ............. TREND           (moderate trend)
    5. vr <= vol_lo ......................... QUIET           (dead, low volatility)
    6. chop & vr >= range_vr ................ WIDE_RANGE      (big two-way swings)
    7. otherwise ............................ TIGHT_RANGE     (small chop) [= default]

DEFAULT REGIME -> STRATEGY MAP (all M5-native, so the router is backtestable on M5;
override `regime_map` to re-wire any slot):
    STRONG_TREND   -> grid_basket_scalp_structure        (strict HH/HL, lowest DD)
    TREND          -> grid_basket_scalp_ma_cross          (trend-follow, flip-close)
    VOLATILE_TREND -> grid_basket_scalp_supertrend        (ATR-trend, rides expansion)
    VOLATILE_CHOP  -> grid_basket_scalp_engulf_recovery   (harvest violent reversals)
    WIDE_RANGE     -> grid_basket_scalp_layered           (park + harvest oscillation)
    TIGHT_RANGE    -> grid_basket_scalp                   (small +$2 targets)
    QUIET          -> grid_basket_scalp                   (small +$2 targets)

Unknown attributes (burst_open, ui_state, request_recovery_burst, params, trail_*,
etc.) are delegated to the ACTIVE sub-strategy via __getattr__, so the live engine
and dashboard see the right knobs for whatever is currently trading. Demo only.

NOTE: on a restart with a basket ALREADY open, the router can't know which
sub-strategy opened it, so it adopts the default manager (layered — richest basket /
recovery handling) until that basket closes. Fresh (flat) starts are exact.
"""

from .base import Strategy, Decision
from .grid_basket_scalp import GridBasketScalp
from .grid_basket_scalp_layered import GridBasketScalpLayered
from .grid_basket_scalp_structure import GridBasketScalpStructure
from .grid_basket_scalp_supertrend import GridBasketScalpSupertrend
from .grid_basket_scalp_ma_cross import GridBasketScalpMaCross
from .grid_basket_scalp_engulf_recovery import GridBasketScalpEngulfRecovery


class RegimeRouter(Strategy):
    key = "regime_router"
    name = "Regime Router (auto-switch)"
    description = ("Detects the market regime (7 buckets: strong/moderate trend, "
                  "volatile trend/chop, wide/tight range, quiet) each time it is flat "
                  "and delegates to the matching basket strategy. Switches only "
                  "between baskets. Demo only.")

    # classes the router can route to (key -> class), for lazy instantiation
    _ROUTE_CLASSES = {
        "grid_basket_scalp": GridBasketScalp,
        "grid_basket_scalp_layered": GridBasketScalpLayered,
        "grid_basket_scalp_structure": GridBasketScalpStructure,
        "grid_basket_scalp_supertrend": GridBasketScalpSupertrend,
        "grid_basket_scalp_ma_cross": GridBasketScalpMaCross,
        "grid_basket_scalp_engulf_recovery": GridBasketScalpEngulfRecovery,
    }

    # regime -> strategy key (override to re-wire). CHANGE ME to swap tools per regime.
    regime_map = {
        "STRONG_TREND":   "grid_basket_scalp_structure",
        "TREND":          "grid_basket_scalp_ma_cross",
        "VOLATILE_TREND": "grid_basket_scalp_supertrend",
        "VOLATILE_CHOP":  "grid_basket_scalp_engulf_recovery",
        "WIDE_RANGE":     "grid_basket_scalp_layered",
        "TIGHT_RANGE":    "grid_basket_scalp",
        "QUIET":          "grid_basket_scalp",
    }
    default_regime = "TIGHT_RANGE"    # fallback when detection isn't ready / ambiguous

    # --- detector settings (all on config.TIMEFRAME) ---
    er_period = 20                    # Kaufman Efficiency Ratio lookback
    atr_fast = 14                     # recent volatility
    atr_slow = 100                    # baseline volatility
    vol_hi = 1.6                      # ATR ratio AT/above this = VOLATILE
    vol_lo = 0.6                      # ATR ratio AT/below this = QUIET
    range_vr = 1.0                    # chop with ATR ratio >= this = WIDE (else TIGHT)
    strong_er = 0.55                  # ER AT/above (+ stacked) = STRONG_TREND
    trend_er = 0.40                   # ER AT/above (+ stacked) = TREND
    rib_fast = 20                     # MA ribbon for trend confirmation
    rib_mid = 50
    rib_slow = 100

    def __init__(self, config):
        super().__init__(config)
        self._subs = {}               # key -> instantiated sub-strategy (lazy)
        self._sub_orig_stop = {}      # key -> the sub's OWN built-in basket_stop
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
                key = self.regime_map[self.default_regime]
                cls = self._ROUTE_CLASSES[key]
            sub = cls(self.config)
            self._subs[key] = sub
            # remember the sub's OWN built-in stop so "default" mode can restore it
            self._sub_orig_stop[key] = getattr(sub, "basket_stop", None)
        return sub

    def _sync_stop(self):
        """Honor the engine's basket-stop control on the ACTIVE sub-strategy. The
        engine pushes its setting onto THIS router's .basket_stop each loop; but the
        SUB makes the real close decision, so pass it down:
          * a concrete value (OFF -> -1e15, DOLLAR/PRICE -> value) -> force on the sub
            (so the dashboard's 'OFF' actually disables the sub's stop too),
          * None (engine 'default' mode) -> restore the sub's OWN built-in stop,
          * unset (no engine, e.g. a backtest) -> leave the sub's own stop untouched."""
        if self._active is None:
            return
        eng = self.__dict__.get("basket_stop", "UNSET")
        if eng == "UNSET":
            return
        if eng is None:
            self._active.basket_stop = self._sub_orig_stop.get(self._active_key)
        else:
            self._active.basket_stop = eng

    def _detect(self, ctx):
        """Classify the current market into one of the 7 regimes. None inputs ->
        default_regime."""
        er = ctx.er(self.er_period)
        af = ctx.atr(self.atr_fast)
        asl = ctx.atr(self.atr_slow)
        if er is None or af is None or asl is None or asl <= 0:
            return self.default_regime
        vr = af / asl
        mf = ctx.ma(self.rib_fast, 0)
        mm = ctx.ma(self.rib_mid, 0)
        ms = ctx.ma(self.rib_slow, 0)
        stacked = (mf is not None and mm is not None and ms is not None and
                   (mf > mm > ms or mf < mm < ms))
        # priority: volatility first, then trend, then quiet, then range width
        if vr >= self.vol_hi:
            return "VOLATILE_TREND" if stacked else "VOLATILE_CHOP"
        if stacked and er >= self.strong_er:
            return "STRONG_TREND"
        if stacked and er >= self.trend_er:
            return "TREND"
        if vr <= self.vol_lo:
            return "QUIET"
        return "WIDE_RANGE" if vr >= self.range_vr else "TIGHT_RANGE"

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
        # push the engine's basket-stop setting (off/dollar/price/default) onto the
        # sub that actually trades, so the dashboard control governs it too.
        self._sync_stop()
        # propagate the engine's logger to whoever is trading
        self._active.log = getattr(self, "log", lambda _m: None)
        # delegate via decide() (not evaluate()) so the active sub-strategy's OWN shared
        # entry filter (e.g. its ADX gate) still applies when reached through the router,
        # exactly as it would running standalone. The router's own adx_min is 0, so this
        # gates once (at the sub) with no double-counting.
        return self._active.decide(ctx)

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
