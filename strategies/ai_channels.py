"""
Strategy — "AI Channels Clustering (flip)"

A single-position, always-in TREND FLIP whose signal is the LuxAlgo "AI Channels
(Clustering)" trend state (os): rolling K-means clustering over the last LEN closes,
centroids sorted; the channel's upper edge is the top cluster centroid, the lower edge
the bottom one. The trend state flips:
    • BULL  when a completed M5 bar CLOSES above the top centroid  → go/stay LONG
    • BEAR  when a completed M5 bar CLOSES below the bottom centroid → go/stay SHORT
    • else it HOLDS the current state.
That os flip IS the stop-and-reverse signal (entry + exit in one): on a flip we close
the old side and open the opposite. NO lock, NO profit cap, NO session window — the raw
positive-skew ride (let the winner run to the next flip) is the only variant that held up
out of sample; every exit add-on (ratchet lock, Thu/Fri, 8am-2pm window) FAILED the OOS
test, so this strategy deliberately keeps none of them.

Entry is CONFIRMED-CLOSE (flip only on a completed M5 bar, non-repainting); the engine's
~1s loop reverses within the same bar (close, then re-open the opposite side next cycle).

VALIDATION (real-tick replay, 0.01 lot, LEN 30 / K 5):
  In-sample 120d ≈ PF 1.14 all-days (recency-leaning). 3-MONTH OOS (May–Aug, the 90 days
  BEFORE the in-sample window, never tuned on) = +$305 PF 1.09, positive in all 3 months
  → held across 4 independent slices. BUT thin: drawdown (−$316) exceeds the 90-day profit,
  ~32% win rate. A real but THIN, bumpy, positive-skew edge — weaker than Signal Forge
  Thu/Fri. DEMO / forward-test ONLY, do NOT scale lots.

CONFIG: AICHAN_LEN (K-means window, default 30), AICHAN_K (clusters, default 5).
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class AIChannels(GridBasketScalp):
    key  = "ai_channels"
    name = "AI Channels Clustering (flip)"
    adx_min = 0            # no shared ADX gate — standalone flip strategy
    description = ("Always-in trend flip on the LuxAlgo AI Channels (K-means clustering) "
                  "trend state: BUY when an M5 bar closes above the top cluster centroid, "
                  "SELL below the bottom, reverse on the opposite flip. No lock, no profit "
                  "cap, no session window (the only variant that survived out-of-sample). "
                  "A real but THIN, bumpy edge (PF ~1.09 on 3-month OOS, drawdown > profit) "
                  "— demo / forward-test only, do not scale lots.")

    # ── single position, always-in reverse (override the GridBasketScalp parent) ──
    max_trades       = 1
    burst_open       = 0
    manages_own_grid = True
    chop_key         = "CHOP_AICHAN"   # optional trend-quality entry gate (ON/OFF, default OFF)
    chop_gauge       = "RWI"           # uses Random Walk Index (the gauge that helped in research)
    new_basket_delay = 0.0
    hedge            = False

    # ── fixed structure ──
    TF   = "M5"
    NEED = 400             # warm-up history for the os state machine

    def __init__(self, config):
        super().__init__(config)
        self._os_state   = None    # current LuxAlgo os (1 = bull, 0 = bear); None = warming
        self._flip_bar_t = None    # time of the bar on which os last changed
        self._proc_bar_t = None    # newest completed bar already folded into os
        self._acted_flip_bar = None  # bar time of the flip we last OPENED on
        self._reset_nrtr()

    # ── knobs ──
    def _len(self): return max(5, int(getattr(self.config, "AICHAN_LEN", 30) or 30))
    def _K(self):   return min(10, max(3, int(getattr(self.config, "AICHAN_K", 5) or 5)))

    # ── optional NRTR trailing-stop exit (default OFF) ──
    # When ON, the open ride also exits if price crosses a ratcheting ATR trail (chandelier:
    # trail = running-extreme −/+ ATR(at entry) × AICHAN_NRTR_MULT), in ADDITION to the channel
    # flip — whichever comes first. Gives this otherwise stop-less strategy a stop. 120d real-tick:
    # ON ~halves drawdown; stacked with the RWI chop filter it lifts PF to ~1.18 (slightly less net
    # than RWI alone — the two are partly redundant). Demo only.
    def _nrtr_on(self):   return bool(getattr(self.config, "AICHAN_NRTR", False))
    def _nrtr_mult(self): return max(0.5, float(getattr(self.config, "AICHAN_NRTR_MULT", 3.5) or 3.5))

    def _reset_nrtr(self):
        self._nrtr_off = None      # ATR(at entry) × mult, fixed for the position
        self._nrtr_ext = None      # best price since entry (max bid long / min ask short)
        self._nrtr_trail = None    # current ratcheting trail level

    def _nrtr_check(self, ctx, d):
        """Return a CLOSE Decision if the NRTR trailing stop is crossed, else None.
        Arms the offset from ATR14 at entry (fixed), then ratchets the trail with the extreme."""
        if self._nrtr_off is None:                 # arm once, at/after entry
            bars = ctx.bars_at(self.TF, 40)
            atr = self._atr_from_bars(bars, 14) if bars else None
            if not atr or atr <= 0:
                return None                        # ATR not ready → no stop this cycle
            entry = float(ctx.positions[0].price_open)
            self._nrtr_off = atr * self._nrtr_mult()
            self._nrtr_ext = entry
            self._nrtr_trail = (entry - self._nrtr_off) if d > 0 else (entry + self._nrtr_off)
        if d > 0:
            px = ctx.bid
            if px > self._nrtr_ext: self._nrtr_ext = px
            self._nrtr_trail = max(self._nrtr_trail, self._nrtr_ext - self._nrtr_off)
            if px <= self._nrtr_trail:
                self._reset_nrtr(); return Decision.close("NRTR trail")
        else:
            px = ctx.ask
            if px < self._nrtr_ext: self._nrtr_ext = px
            self._nrtr_trail = min(self._nrtr_trail, self._nrtr_ext + self._nrtr_off)
            if px >= self._nrtr_trail:
                self._reset_nrtr(); return Decision.close("NRTR trail")
        return None

    # ── faithful 1-D K-means over a window (Pine percentile seeds, sorted centroids) ──
    @staticmethod
    def _kmeans(w, K, maxiter=100):
        n = len(w)
        s = sorted(w)
        cent = []
        for j in range(1, K + 1):                 # percentile_linear_interpolation seeds
            p = int(j / (K + 1) * 100) / 100.0
            idx = p * (n - 1); lo = int(idx); frac = idx - lo
            cent.append(s[lo] + frac * (s[lo + 1] - s[lo]) if lo + 1 < n else s[lo])
        cent.sort()
        for _ in range(maxiter):
            sums = [0.0] * K; cnts = [0] * K
            for x in w:
                bi = 0; bd = abs(x - cent[0])
                for kk in range(1, K):
                    d = abs(x - cent[kk])
                    if d < bd: bd = d; bi = kk
                sums[bi] += x; cnts[bi] += 1
            new = cent[:]
            for kk in range(K):
                if cnts[kk]: new[kk] = sums[kk] / cnts[kk]   # empty cluster keeps old centroid
            if new[0] == cent[0] and new[1] == cent[1] and new[2] == cent[2]:
                cent = new; break
            cent = new
        cent.sort()
        return cent

    def _step_os(self, C, T, i):
        """Fold bar i into the os state (close vs the top/bottom cluster centroid)."""
        Lw = self._len()
        w = C[i - Lw + 1:i + 1]
        cent = self._kmeans(w, self._K())
        upper = cent[-1]; lower = cent[0]; c = C[i]
        if   c > upper: new = 1
        elif c < lower: new = 0
        else:           new = self._os_state
        if new != self._os_state:
            self._os_state = new
            self._flip_bar_t = T[i]

    def _update_os(self, ctx):
        """Return (dir_now[+1/-1], fresh_flip_time|None, last_bar_time). Incremental: only
        newly-closed bars are folded in, so it is cheap on the ~1s loop and in backtests.
        No look-ahead (completed bars only)."""
        bars = ctx.bars_at(self.TF, self.NEED)
        if not bars:
            return None, None, None
        C = [b["close"] for b in bars]; T = [b["time"] for b in bars]
        n = len(C); Lw = self._len()
        if n < Lw + 1:
            return None, None, None
        if self._os_state is None:                 # warm up over the whole window once
            self._os_state = 0; self._flip_bar_t = None
            for i in range(Lw - 1, n):
                self._step_os(C, T, i)
            self._proc_bar_t = T[-1]
            # don't chase a trend already underway at startup: treat the pre-existing
            # flip as already acted on, so the first entry is the NEXT genuine flip.
            if self._acted_flip_bar is None:
                self._acted_flip_bar = self._flip_bar_t
        else:                                      # fold in any newly-closed bars
            for i in range(n):
                if T[i] > self._proc_bar_t and i >= Lw - 1:
                    self._step_os(C, T, i)
            self._proc_bar_t = T[-1]
        dir_now = 1 if self._os_state == 1 else -1
        return dir_now, self._flip_bar_t, T[-1]

    def signal(self, ctx):
        d = self._update_os(ctx)[0]
        return "BUY" if d == 1 else "SELL" if d == -1 else None

    def evaluate(self, ctx):
        dir_now, flip_bar, lb = self._update_os(ctx)
        if dir_now is None:
            return Decision.hold("AI Channels warming up")

        if ctx.count:                               # in a position
            d = 1 if ctx.direction == "BUY" else -1
            if self._nrtr_on():                     # optional trailing-stop exit (risk control first)
                ex = self._nrtr_check(ctx, d)
                if ex is not None:
                    return ex
            if dir_now != d:
                self._reset_nrtr()
                return Decision.close("channel flip")
            return Decision.hold(f"riding {ctx.direction} {ctx.pnl:+.1f}")

        # flat → open on any flip we haven't acted on yet (so a reverse fires on the next
        # cycle whether that is the same bar (live 1s loop) or the next bar (bar backtest)).
        self._reset_nrtr()
        if flip_bar is None:
            return Decision.hold(f"AI Channels {'BUY' if dir_now > 0 else 'SELL'} — waiting for a flip")
        if self._acted_flip_bar == flip_bar:
            return Decision.hold(f"AI Channels {'BUY' if dir_now > 0 else 'SELL'} — waiting for the next flip")
        self._acted_flip_bar = flip_bar
        return Decision.open("BUY" if dir_now > 0 else "SELL", self.lot_for(1))

    def params(self):
        return {
            "ENTRY": f"AI Channels K-means os-flip (M5): BUY when close breaks above the top "
                     f"cluster centroid, SELL below the bottom (window {self._len()}, K {self._K()})",
            "EXIT": ("reverse on the opposite flip" + (
                     f" OR NRTR trailing stop ({self._nrtr_mult():g}×ATR14, ratcheting)" if self._nrtr_on()
                     else " only — NO lock/cap/window (raw positive-skew ride that survived 3-month OOS; "
                          "optional NRTR trailing stop available, currently OFF)")),
            "DAYS": "ALL days / all hours",
            "LOT": self.lot_for(1),
            "SAFETY": "demo / forward-test — THIN edge (PF ~1.09 on 3-month OOS, drawdown > "
                      "profit, ~32% win rate); do NOT scale lots",
        }
