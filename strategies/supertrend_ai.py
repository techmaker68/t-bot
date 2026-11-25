"""
Strategy — "SuperTrend AI (adaptive clustering)"

A basket scalper whose TREND DIRECTION comes from a faithful reimplementation of
LuxAlgo's "SuperTrend AI (Clustering)" (CC BY-NC-SA, © LuxAlgo). Instead of a fixed
SuperTrend factor, the indicator evaluates a SuperTrend across a factor range
(1.0..5.0 step 0.5), scores each factor's recent performance, and k-means-clusters
those scores into three groups each bar; the "Best" cluster's average factor drives
the live adaptive trailing stop. Direction = stop below price -> long, above -> short.

Everything else (burst legs, profit_target, basket_stop, the basket/grid mechanics) is
inherited from GridBasketScalp, so it works with the shared dashboard controls
(Basket legs, Basket profit target, Basket stop).

The adaptive factor is maintained INCREMENTALLY, bar by bar on config.TIMEFRAME (M5 by
default), exactly as the Pine script computes it live — state is seeded from recent
history on the first call so it is usable without a long warm-up.

HONEST NOTE (session research): across faithful tick tests the adaptive factor was NOT
better than a plain fixed SuperTrend on gold — it adds no edge there. Provided as a
selectable tool; demo only, fixed 0.01 lot.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


def _pctl_linear(sorted_vals, p):
    """Linear-interpolation percentile (matches Pine percentile_linear_interpolation)."""
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    if n == 1:
        return sorted_vals[0]
    rank = p / 100.0 * (n - 1)
    lo = int(rank)
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (rank - lo)


class _STAI:
    """Incremental SuperTrend-AI: feed one bar (high, low, close) per call; returns the
    adaptive trend direction (1 = uptrend/stop-below, 0 = downtrend/stop-above, or None
    while warming up). Maintains per-factor SuperTrends + performance EMAs + a Wilder
    ATR, re-clusters each bar, and uses the Best cluster's average factor."""

    def __init__(self, length=10, min_mult=1.0, max_mult=5.0, step=0.5,
                 perf_alpha=10.0, max_iter=50):
        self.length = int(length)
        self.alpha = 2.0 / (float(perf_alpha) + 1.0)
        self.max_iter = int(max_iter)
        nf = int(round((max_mult - min_mult) / step)) + 1
        self.factors = [min_mult + i * step for i in range(nf)]
        self.nf = nf
        self.f_upper = [None] * nf
        self.f_lower = [None] * nf
        self.f_output = [None] * nf
        self.f_perf = [0.0] * nf
        self.f_trend = [0] * nf
        self.a_upper = None
        self.a_lower = None
        self.a_os = 0
        self.target_factor = None
        self.prev_close = None
        self.atr = None
        self._trs = []
        self.den = None                     # ta.ema(|close-close[1]|, perf_alpha) -> strength denom
        self.os = None                      # last adaptive direction (1/0) or None
        self.strength = None                # LuxAlgo signal strength (int ~0-9) at the latest bar
        # --- trailing-stop flat/step tracking (for v2's "trade only when moving" filter) ---
        self.ts = None                      # adaptive trailing-stop level this bar
        self._prev_os = None                # os of the previous bar (to know we're in the same leg)
        self.flat = False                   # True = stop did NOT move this bar (within a trend leg)
        self.flat_bars = 0                  # consecutive flat bars in the current leg
        self.step_dir = 0                   # +1 stop stepped up, -1 stepped down, 0 flat / flip bar

    def step(self, high, low, close):
        # --- Wilder ATR(length) ---
        if self.prev_close is None:
            tr = high - low
        else:
            tr = max(high - low, abs(high - self.prev_close), abs(low - self.prev_close))
        if self.atr is None:
            self._trs.append(tr)
            if len(self._trs) >= self.length:
                self.atr = sum(self._trs) / self.length
        else:
            self.atr = (self.atr * (self.length - 1) + tr) / self.length
        a = self.atr
        first = self.prev_close is None
        cp = self.prev_close if not first else close
        self.prev_close = close
        # strength denominator EMA — runs every bar from the first real delta (seed = first |Δclose|)
        if not first:
            adc = abs(close - cp)
            self.den = adc if self.den is None else self.den + self.alpha * (adc - self.den)
        if a is None:
            return None
        hl2 = (high + low) / 2.0
        c = close
        # --- per-factor SuperTrends + performance (Pine ordering) ---
        for k in range(self.nf):
            up = hl2 + a * self.factors[k]
            dn = hl2 - a * self.factors[k]
            pu = self.f_upper[k] if self.f_upper[k] is not None else up
            pl = self.f_lower[k] if self.f_lower[k] is not None else dn
            trk = self.f_trend[k]
            trk = 1 if c > pu else (0 if c < pl else trk)
            nu = min(up, pu) if cp < pu else up
            nl = max(dn, pl) if cp > pl else dn
            op = self.f_output[k]
            diff = (1.0 if (cp - op) > 0 else (-1.0 if (cp - op) < 0 else 0.0)) if op is not None else 0.0
            self.f_perf[k] += self.alpha * ((c - cp) * diff - self.f_perf[k])
            self.f_trend[k] = trk
            self.f_upper[k] = nu
            self.f_lower[k] = nl
            self.f_output[k] = nl if trk == 1 else nu
        # --- k-means on perf (3 clusters, centroids seeded from quartiles) ---
        data = list(self.f_perf)
        sv = sorted(data)
        cents = [_pctl_linear(sv, 25), _pctl_linear(sv, 50), _pctl_linear(sv, 75)]
        cl_fac = [[], [], []]
        for _ in range(self.max_iter):
            cp3 = [[], [], []]
            cl_fac = [[], [], []]
            for i, v in enumerate(data):
                dists = [abs(v - cents[0]), abs(v - cents[1]), abs(v - cents[2])]
                idx = dists.index(min(dists))
                cp3[idx].append(v)
                cl_fac[idx].append(self.factors[i])
            newc = [(sum(cp3[j]) / len(cp3[j])) if cp3[j] else cents[j] for j in range(3)]
            if newc == cents:
                break
            cents = newc
        best = cl_fac[2]                    # "Best" cluster = highest centroid (index 2)
        best_perf = cp3[2]                  # its performance values (same cluster membership)
        if best:
            self.target_factor = sum(best) / len(best)
        # --- LuxAlgo signal strength = int(10 * max(avg best-cluster perf, 0) / den) ---
        if best_perf and self.den is not None and self.den > 0:
            num = sum(best_perf) / len(best_perf)
            self.strength = int(max(num, 0.0) / self.den * 10.0)   # int() truncates toward 0, like Pine
        # --- final adaptive SuperTrend with the chosen factor ---
        if self.target_factor is not None:
            up = hl2 + a * self.target_factor
            dn = hl2 - a * self.target_factor
            pu = self.a_upper if self.a_upper is not None else up
            pl = self.a_lower if self.a_lower is not None else dn
            self.a_upper = min(up, pu) if cp < pu else up
            self.a_lower = max(dn, pl) if cp > pl else dn
            self.a_os = 1 if c > self.a_upper else (0 if c < self.a_lower else self.a_os)
            self.os = self.a_os
            # flat/step tracking: within the SAME leg the stop only ratchets favorably
            # or holds EXACTLY flat (min/max carries the old value forward bit-for-bit).
            ts = self.a_lower if self.a_os == 1 else self.a_upper
            if self.ts is not None and self._prev_os == self.a_os:
                if ts == self.ts:
                    self.flat = True; self.flat_bars += 1; self.step_dir = 0
                else:
                    self.flat = False; self.flat_bars = 0
                    self.step_dir = 1 if ts > self.ts else -1
            else:                               # first bar or a flip = not a flat hold
                self.flat = False; self.flat_bars = 0; self.step_dir = 0
            self.ts = ts
            self._prev_os = self.a_os
        return self.os

    def peek(self, high, low, close):
        """LIVE (forming-bar) adaptive direction WITHOUT mutating committed state — recomputes
        the adaptive stop on the current forming bar and returns 1 (up) / 0 (down), exactly as
        the indicator flips INTRABAR (matches the chart's live flash, no bar-close lag). Uses the
        committed ATR/target_factor/stops as the base (the factor barely moves intrabar). Returns
        the committed os if not warmed up."""
        if self.atr is None or self.target_factor is None or self.prev_close is None:
            return self.os
        tr = max(high - low, abs(high - self.prev_close), abs(low - self.prev_close))
        atr = (self.atr * (self.length - 1) + tr) / self.length      # forming-bar ATR (not committed)
        hl2 = (high + low) / 2.0
        up = hl2 + atr * self.target_factor
        dn = hl2 - atr * self.target_factor
        cp = self.prev_close
        pu = self.a_upper if self.a_upper is not None else up
        pl = self.a_lower if self.a_lower is not None else dn
        a_upper = min(up, pu) if cp < pu else up
        a_lower = max(dn, pl) if cp > pl else dn
        return 1 if close > a_upper else (0 if close < a_lower else self.a_os)


class SupertrendAI(GridBasketScalp):
    key = "supertrend_ai"
    name = "SuperTrend AI (adaptive clustering)"
    adx_min = 0                              # no ADX gate; the ST-AI IS the trend filter
    description = ("Basket scalper whose direction is LuxAlgo's SuperTrend AI: the ATR "
                   "factor is re-chosen each bar by k-means clustering the per-factor "
                   "performance (best cluster's average). Long when the adaptive trailing "
                   "stop is below price, short when above. Uses the shared basket controls "
                   "(legs / profit target / stop). No edge over a plain SuperTrend on gold "
                   "in testing — demo only.")

    # SuperTrend AI parameters (LuxAlgo defaults)
    stai_length = 10
    stai_min = 1.0
    stai_max = 5.0
    stai_step = 0.5
    stai_perf_alpha = 10.0
    stai_warmup = 400                        # bars seeded from history on first call

    def __init__(self, config):
        super().__init__(config)
        self._stai = _STAI(self.stai_length, self.stai_min, self.stai_max,
                           self.stai_step, self.stai_perf_alpha)
        self._stai_last_bar = None
        self._stai_dir = None
        self._stai_strength = None           # latest LuxAlgo signal strength (int ~0-9), read-only
        self._seeded = False

    @property
    def flip_exit(self):
        """Trend-flip exit, driven by config.STAI_FLIP_EXIT (dashboard-editable,
        live). True -> close the basket when the signal flips against it; False ->
        hold to target/stop like the clip scalpers."""
        return bool(getattr(self.config, "STAI_FLIP_EXIT", True))

    def evaluate(self, ctx):
        """Inherit Grid Basket Scalp's full open/add/close logic, then layer the
        SuperTrend-AI TREND-FLIP EXIT on top — kept entirely in THIS file so the
        shared GridBasketScalp is untouched.

        super().evaluate() already handles +target / basket_stop (those keep priority:
        they return CLOSE and we pass it through) and the OPEN when flat. Only when an
        open basket is being HELD or topped up (ADD) and the signal has flipped against
        it do we override that to a close. A manual override pins the direction, so
        signal() won't flip and this never fires."""
        d = super().evaluate(ctx)
        if (ctx.count and self.flip_exit and d is not None
                and d.kind in (Decision.HOLD, Decision.ADD)):
            sig = self.signal(ctx)
            if sig in ("BUY", "SELL") and sig != ctx.direction:
                return Decision.close("trend flip")
        return d

    def decide(self, ctx):
        """Apply the shared gates (base), then the SuperTrend-AI STRENGTH SELECTOR:
        block a NEW basket OPEN whose signal strength is below config.STAI_STRENGTH_MIN
        (0 = take all). Entries only — exits and the flip-exit are never blocked, so a
        weak flip still cuts an open basket; this only decides which signals START one."""
        d = super().decide(ctx)
        if d is not None and d.kind == Decision.OPEN:
            smin = int(getattr(self.config, "STAI_STRENGTH_MIN", 0) or 0)
            if smin > 0:
                s = self._stai_strength
                if s is None or s < smin:
                    shown = "n/a" if s is None else str(s)
                    return Decision.hold(f"ST-AI strength {shown}<{smin}")
        return d

    def signal(self, ctx):
        """Direction from the adaptive SuperTrend (updated on each new completed bar of
        config.TIMEFRAME). A manual trend override wins, like the other strategies."""
        ov = getattr(ctx, "trend_override", None)
        if ov in ("BUY", "SELL"):
            return ov
        tf = getattr(self.config, "TIMEFRAME", "M5")
        # seed state from recent history on the first call (so it's usable immediately)
        if not self._seeded:
            hist = ctx.bars_at(tf, self.stai_warmup)
            if hist:
                for hb in hist:
                    self._stai.step(hb["high"], hb["low"], hb["close"])
                self._stai_dir = self._stai.os
                self._stai_strength = self._stai.strength
                self._stai_last_bar = hist[-1].get("time")
                self._seeded = True
        # advance one step on each NEW completed bar
        bar = ctx.bar_at(tf, 0)
        if bar is not None:
            t = bar.get("time")
            if t != self._stai_last_bar:
                self._stai_last_bar = t
                d = self._stai.step(bar["high"], bar["low"], bar["close"])
                if d is not None:
                    self._stai_dir = d
                self._stai_strength = self._stai.strength
        if self._stai_dir is None:
            return None
        return "BUY" if self._stai_dir == 1 else "SELL"
