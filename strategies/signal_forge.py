"""
Strategy — "Signal Forge — Thu/Fri trend confluence (ATR trail ride)"

A single-position TREND RIDE whose ENTRY is the LuxAlgo "Signal Forge" strict
confluence of five filters, and whose EXIT is an ATR take-profit / stop / ratcheting
trail. The whole thing is the config that session-research validated on gold:

  ENTRY (all five must agree on a completed M5 bar — "Require All" / strict):
    • SMA cross      fast 10 > slow 20                 (bull) / <           (bear)
    • RSI(14)        > 50                               / < 50
    • MACD(12,26,9)  line > signal                      / line < signal
    • SuperTrend(3.0, 10)  up-trend                      / down-trend
    • ADX(14) > 20 AND DI+ > DI-  (the chop gate)        / DI- > DI+
  Entry is EDGE-triggered: taken on the bar the confluence FIRST turns to a side
  (not every bar it stays there), one position at a time.

  EXIT (ATR(14), PRICE-based — manages its own, NOT the dashboard basket controls):
    • Take profit : entry ± 2.0 × ATR
    • Hard stop   : entry ∓ 2.5 × ATR  (rarely hit — the trail is tighter)
    • Trail       : 1.5 × ATR, ratcheting on each M5 bar close (never loosens),
                    so a winner is locked progressively. This LOOSER 1.5-ATR trail
                    (vs the indicator's tight 1.0 default) is the tuned lever that
                    turned the config from break-even to positive.
    • Trend flip  : opposite confluence prints → close and allow the new leg.

  DAY-OF-WEEK FILTER (the key robustness lever — knob SIGNAL_FORGE_THU_FRI_ONLY,
    default True): only ENTER on Thursday & Friday (UTC). Validation showed Thu/Fri
    carry the edge (positive in BOTH walk-forward halves, PF ~1.3) while Mon–Wed are
    a consistent drag; late-week is when gold's macro drivers (Thu claims, Fri NFP /
    month-end) produce the sustained directional moves this trend-follower needs.
    Set the knob False to trade all days (weaker, ~PF 1.06).

VALIDATION (session research, XAUUSD 0.01 lot, 120d real-tick replay with spread):
  Thu/Fri-only = n≈291, PF ≈ 1.31, 3/4 quarters (4th flat), IS ≈ OOS (NOT recency-
  driven). A mined day-of-week dimension on a thin sample — DEMO / forward-test ONLY,
  do NOT scale lots, and the forward test is the real proof.

CONFIG: SIGNAL_FORGE_THU_FRI_ONLY (bool, default True). All filter periods and the
  ATR exit multipliers are fixed to the validated values (not exposed as knobs on
  purpose — they were tuned together; loosening one invalidates the walk-forward).
"""

import datetime

from .grid_basket_scalp_supertrend import GridBasketScalpSupertrend
from .base import Decision


class SignalForge(GridBasketScalpSupertrend):
    key = "signal_forge"
    name = "Signal Forge — Thu/Fri trend confluence"
    adx_min = 0            # ADX is one of the 5 confluence filters, applied in-strategy (not the shared gate)
    description = ("Single-position trend ride: enter on the LuxAlgo Signal Forge strict "
                  "5-filter confluence (SMA+RSI+MACD+SuperTrend+ADX all agree), ride with "
                  "an ATR take-profit / stop / ratcheting 1.5-ATR trail, and — by default — "
                  "only enter Thursday & Friday (the validated late-week edge). Demo / "
                  "forward-test only; thin sample, do not scale lots.")

    # ── single position, no grid / burst / cool-off (override the GridBasketScalp parent) ──
    max_trades              = 1
    burst_open              = 0
    manages_own_grid        = True
    new_basket_delay        = 0.0
    hedge                   = False
    entries_on_new_bar_only = True     # enter on the M5 bar close (the validated cadence)
    entry_bar_tf            = "M5"

    # ── fixed validated parameters (deliberately NOT knobs) ──
    TF          = "M5"
    SMA_FAST, SMA_SLOW   = 10, 20
    RSI_LEN     = 14
    MACD_F, MACD_S, MACD_SIG = 12, 26, 9
    ST_FACTOR, ST_LEN    = 3.0, 10
    ADX_LEN, ADX_THR     = 14, 20.0
    ATR_LEN     = 14
    TP_MULT, SL_MULT, TRAIL_MULT = 2.0, 2.5, 1.5
    THU_FRI     = (3, 4)               # UTC weekday indices (Mon=0): Thursday, Friday
    NEED        = 400                  # completed M5 bars pulled for the indicators (ample warmup)
    NEED_MIN    = 120

    def __init__(self, config):
        super().__init__(config)
        self._reset_pos()

    def _reset_pos(self):
        self._entry = None             # entry fill price (None = no live levels set yet)
        self._dir_i = 0                # +1 long / -1 short
        self._stop = self._tp = self._trail = None
        self._ratchet_bar = None       # time of the last completed bar used to ratchet the trail

    # ── knob ──
    def _thu_fri_only(self):
        return bool(getattr(self.config, "SIGNAL_FORGE_THU_FRI_ONLY", True))

    # ── indicator helpers (computed on the given closes/highs/lows; match the backtest) ──
    @staticmethod
    def _sma(src, p):
        n = len(src); r = [None] * n; s = 0.0
        for i in range(n):
            s += src[i]
            if i >= p: s -= src[i - p]
            if i >= p - 1: r[i] = s / p
        return r

    @staticmethod
    def _ema(src, p):
        n = len(src); r = [None] * n
        if not n: return r
        a = 2.0 / (p + 1); r[0] = src[0]
        for i in range(1, n): r[i] = a * src[i] + (1 - a) * r[i - 1]
        return r

    @staticmethod
    def _rma(src, p):
        n = len(src); r = [None] * n
        if n <= p: return r
        r[p] = sum(src[1:p + 1]) / p
        for i in range(p + 1, n): r[i] = (r[i - 1] * (p - 1) + src[i]) / p
        return r

    def _rsi(self, C, p):
        n = len(C); r = [None] * n
        if n <= p: return r
        g = ls = 0.0
        for i in range(1, p + 1):
            ch = C[i] - C[i - 1]; g += max(ch, 0.0); ls += max(-ch, 0.0)
        ag = g / p; al = ls / p
        r[p] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
        for i in range(p + 1, n):
            ch = C[i] - C[i - 1]
            ag = (ag * (p - 1) + max(ch, 0.0)) / p
            al = (al * (p - 1) + max(-ch, 0.0)) / p
            r[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
        return r

    def _supertrend_dir_series(self, H, L, C):
        """Pine ta.supertrend(ST_FACTOR, ST_LEN) direction: -1 = up-trend, +1 = down."""
        n = len(C)
        tr = [0.0] * n
        for i in range(1, n):
            tr[i] = max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1]))
        atr = self._rma(tr, self.ST_LEN)
        d = [None] * n; pU = pL = pST = None
        for i in range(n):
            if atr[i] is None: continue
            hl2 = (H[i] + L[i]) / 2
            up = hl2 + self.ST_FACTOR * atr[i]; lo = hl2 - self.ST_FACTOR * atr[i]
            ppL = pL if pL is not None else lo; ppU = pU if pU is not None else up
            lo = lo if (lo > ppL or C[i - 1] < ppL) else ppL
            up = up if (up < ppU or C[i - 1] > ppU) else ppU
            if pST is None:
                di = 1
            elif pST == ppU:
                di = -1 if C[i] > up else 1
            else:
                di = 1 if C[i] < lo else -1
            d[i] = di; pU = up; pL = lo; pST = lo if di == -1 else up
        return d

    def _adx_di_series(self, H, L, C):
        """Pine ta.dmi(ADX_LEN, ADX_LEN): returns (adx, di_plus, di_minus) series (Wilder)."""
        n = len(C)
        tr = [0.0] * n; pdm = [0.0] * n; ndm = [0.0] * n
        for i in range(1, n):
            u = H[i] - H[i - 1]; dn = L[i - 1] - L[i]
            pdm[i] = u if (u > dn and u > 0) else 0.0
            ndm[i] = dn if (dn > u and dn > 0) else 0.0
            tr[i] = max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1]))
        trur = self._rma(tr, self.ADX_LEN); rp = self._rma(pdm, self.ADX_LEN); rm = self._rma(ndm, self.ADX_LEN)
        dip = [None] * n; dim = [None] * n; dx = [0.0] * n
        for i in range(n):
            if trur[i] and trur[i] > 0 and rp[i] is not None:
                dip[i] = 100 * rp[i] / trur[i]; dim[i] = 100 * rm[i] / trur[i]
                s = dip[i] + dim[i]; dx[i] = 100 * abs(dip[i] - dim[i]) / (s if s != 0 else 1)
        adx = self._rma(dx, self.ADX_LEN)
        return adx, dip, dim

    def _conf_pair(self, ctx):
        """(confluence_now, confluence_prev) on the last two COMPLETED M5 bars — each
        'BUY' / 'SELL' / None. No look-ahead (completed bars only). Returns (None, None)
        until there is enough history."""
        bars = ctx.bars_at(self.TF, self.NEED)
        if not bars or len(bars) < self.NEED_MIN:
            return (None, None)
        H = [b["high"] for b in bars]; L = [b["low"] for b in bars]; C = [b["close"] for b in bars]
        smaF = self._sma(C, self.SMA_FAST); smaS = self._sma(C, self.SMA_SLOW)
        rsi = self._rsi(C, self.RSI_LEN)
        emaF = self._ema(C, self.MACD_F); emaS = self._ema(C, self.MACD_S)
        macd = [emaF[i] - emaS[i] for i in range(len(C))]
        sig = self._ema(macd, self.MACD_SIG)
        stdir = self._supertrend_dir_series(H, L, C)
        adx, dip, dim = self._adx_di_series(H, L, C)

        def bias(i):
            if i < 1 or None in (smaF[i], smaS[i], rsi[i], sig[i], stdir[i], adx[i], dip[i], emaS[i]):
                return None
            trending_up = adx[i] > self.ADX_THR and dip[i] > dim[i]
            trending_dn = adx[i] > self.ADX_THR and dim[i] > dip[i]
            if smaF[i] > smaS[i] and rsi[i] > 50 and macd[i] > sig[i] and stdir[i] == -1 and trending_up:
                return "BUY"
            if smaF[i] < smaS[i] and rsi[i] < 50 and macd[i] < sig[i] and stdir[i] == 1 and trending_dn:
                return "SELL"
            return None

        n = len(C)
        return (bias(n - 1), bias(n - 2))

    def signal(self, ctx):
        """Current confluence direction (for the dashboard 'trend' display and the
        flip exit). None = no side agrees right now."""
        return self._conf_pair(ctx)[0]

    def _atr(self, ctx):
        bars = ctx.bars_at(self.TF, self.NEED)
        return self._atr_from_bars(bars, self.ATR_LEN) if bars else None

    # ── main loop ──
    def evaluate(self, ctx):
        # ----- manage an open ride -----
        if ctx.count:
            d = 1 if ctx.direction == "BUY" else -1
            # (re)build the ATR exit levels from the real fill once, on the first manage cycle
            if self._entry is None:
                atr0 = self._atr(ctx)
                if atr0 is None or atr0 <= 0:
                    return Decision.hold("ATR warming up")
                self._entry = float(ctx.positions[0].price_open)
                self._dir_i = d
                self._stop  = self._entry - d * self.SL_MULT * atr0
                self._tp    = self._entry + d * self.TP_MULT * atr0
                self._trail = self._entry - d * self.TRAIL_MULT * atr0
                bars = ctx.bars_at(self.TF, self.NEED)
                self._ratchet_bar = bars[-1]["time"] if bars else None

            # 1) opposite confluence -> flip out of the ride
            conf_now = self._conf_pair(ctx)[0]
            opp = "SELL" if d > 0 else "BUY"
            if conf_now == opp:
                self._reset_pos()
                return Decision.close("trend flip")

            # 2) ratchet the trail on each NEW completed M5 bar (never loosens)
            bars = ctx.bars_at(self.TF, self.NEED)
            if bars and bars[-1]["time"] != self._ratchet_bar:
                self._ratchet_bar = bars[-1]["time"]
                atr_now = self._atr_from_bars(bars, self.ATR_LEN)
                if atr_now and atr_now > 0:
                    close = bars[-1]["close"]
                    if d > 0:
                        self._trail = max(self._trail, close - self.TRAIL_MULT * atr_now)
                    else:
                        self._trail = min(self._trail, close + self.TRAIL_MULT * atr_now)

            # 3) ATR price exits — a long is closed at the BID, a short at the ASK
            if d > 0:
                px = ctx.bid
                if px <= self._stop:  self._reset_pos(); return Decision.close("stop")
                if px <= self._trail: self._reset_pos(); return Decision.close("trail")
                if px >= self._tp:    self._reset_pos(); return Decision.close("target")
            else:
                px = ctx.ask
                if px >= self._stop:  self._reset_pos(); return Decision.close("stop")
                if px >= self._trail: self._reset_pos(); return Decision.close("trail")
                if px <= self._tp:    self._reset_pos(); return Decision.close("target")

            return Decision.hold(f"riding {ctx.direction} {ctx.pnl:+.1f}")

        # ----- flat: look for a fresh confluence edge -----
        self._reset_pos()
        conf_now, conf_prev = self._conf_pair(ctx)
        if conf_now is None:
            return Decision.hold("no confluence")
        # EDGE-trigger: only the bar the confluence FIRST turns to this side opens a trade
        if conf_now == conf_prev:
            return Decision.hold(f"{conf_now} already in progress — waiting for a fresh signal")
        # day-of-week filter (default Thu/Fri only)
        if self._thu_fri_only():
            t = getattr(ctx.tick, "time", None)
            wd = datetime.datetime.utcfromtimestamp(int(t)).weekday() if t is not None else None
            if wd not in self.THU_FRI:
                return Decision.hold("off-day (Thu/Fri only)")
        return Decision.open(conf_now, self.lot_for(1))

    def params(self):
        return {
            "ENTRY": "strict 5-filter confluence: SMA10/20 + RSI14>50 + MACD12/26/9 + SuperTrend3/10 + ADX14>20/DI (edge-triggered)",
            "EXIT": f"ATR14 — TP {self.TP_MULT}x / stop {self.SL_MULT}x / trail {self.TRAIL_MULT}x (ratchets on M5 close) + trend-flip; manages its own exit, NOT the dashboard basket controls",
            "DAYS": "Thu & Fri only (UTC)" if self._thu_fri_only() else "ALL days (SIGNAL_FORGE_THU_FRI_ONLY = False)",
            "LOT": getattr(self.config, "LOT", 0.01),
            "SAFETY": "demo / forward-test — thin sample, mined day-of-week filter, do NOT scale lots",
        }
