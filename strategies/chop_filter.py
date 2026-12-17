"""
strategies/chop_filter.py — OPTIONAL per-strategy TREND-QUALITY entry gate ("chop filter").

A strategy opts in by setting a class attribute `chop_key` to its config flag name, e.g.
`chop_key = "CHOP_AICHAN"`. The base Strategy.decide() then reads that config value and, on a
NEW ENTRY only (OPEN/ADD), calls allows() below. EXITS are never gated. Default is "OFF"
(no gate), so nothing changes until the flag is switched on from the dashboard/config.

Two gauges, both faithful ports of the LuxAlgo indicators, measured on COMPLETED M5 bars
(no look-ahead — same maths live and in the tick-replay research):

  "RWI" — Random Walk Index. For each lookback n in [8,64]:
            highLeg = (H - L[n]) / (ATR(n)·√n) ,  lowLeg = (H[n] - L) / (ATR(n)·√n)
          keep the max of each leg across the scan; "trend" = max(RWI_high, RWI_low) >= CHOP_RWI_MIN
          (indicator default 1.0 = displaced further than a random walk of the same volatility).

  "TQC" — Trend-quality Composite = mean of five 0-100 scores, EMA(3)-smoothed:
            RAVI(7/65) percentile, Kaufman Efficiency Ratio(14), directional consistency(14),
            R-squared(14)·100, and ATR-normalised regression-slope percentile.
          "trend" = score >= CHOP_TQC_MIN (high-quality tier; 55 = validated for gold M5).

Research (120d XAUUSDm real-tick, per-strategy): RWI>=1.0 helps AI Channels (keeps ~94% of profit,
~halves drawdown, fixes the Oct chop) and Elder (risk-adjusted); TQC>=55 turns Mamba positive.
It HURTS the already-filtered strategies (ST-AI v3/v2, Signal Forge), so it is wired only where it
helped. Demo / forward-test; 0.01 lot. On warm-up / insufficient history the gate FAILS OPEN
(entry allowed) so it can never be stricter than "off".
"""

import math

# bars requested from the context; enough for TQC's sma65 + 100-bar percentile windows.
NEED_BARS = 240
_MIN_RWI  = 66     # need > nmax (64) + 1 bar of TR history
_MIN_TQC  = 170    # sma65 (65) + percentile window (100) + a little slack


def rwi_value(bars, nmin=8, nmax=64):
    """Random Walk Index max-leg at the LAST bar of `bars` (oldest->newest OHLC dicts).
    None if there isn't enough history."""
    n = len(bars)
    if n < nmax + 1:
        return None
    H = [b["high"] for b in bars]; L = [b["low"] for b in bars]; C = [b["close"] for b in bars]
    TR = [0.0] * n
    for i in range(1, n):
        TR[i] = max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1]))
    i = n - 1
    trsum = 0.0; hi = None; lo = None
    for k in range(1, nmax + 1):
        trsum += TR[i - (k - 1)]
        if k >= nmin:
            atrn = trsum / k
            denom = atrn * math.sqrt(k)
            if denom > 0:
                hl = (H[i] - L[i - k]) / denom
                ll = (H[i - k] - L[i]) / denom
                if hi is None or hl > hi:
                    hi = hl
                if lo is None or ll > lo:
                    lo = ll
    if hi is None or lo is None:
        return None
    return max(hi, lo)


def tqc_value(bars, qlen=14, nlen=100, smooth=3):
    """Trend-quality Composite (EMA-smoothed) at the LAST bar of `bars`. None if short."""
    n = len(bars)
    if n < _MIN_TQC:
        return None
    C = [b["close"] for b in bars]; H = [b["high"] for b in bars]; L = [b["low"] for b in bars]
    # Wilder ATR14 (for the vol-adjusted slope)
    TR = [0.0] * n
    for i in range(1, n):
        TR[i] = max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1]))
    ATR = [None] * n
    if n > 14:
        ATR[14] = sum(TR[1:15]) / 14
        for i in range(15, n):
            ATR[i] = (ATR[i - 1] * 13 + TR[i]) / 14

    def sma(arr, w):
        out = [None] * n; q = []; s = 0.0
        for i in range(n):
            v = arr[i] if arr[i] is not None else 0.0
            q.append(v); s += v
            if len(q) > w:
                s -= q.pop(0)
            if i >= w - 1 and all(arr[j] is not None for j in range(i - w + 1, i + 1)):
                out[i] = s / w
        return out

    def percentrank(arr, length):
        out = [None] * n
        for i in range(length, n):
            cur = arr[i]
            if cur is None:
                continue
            cnt = tot = 0
            for k in range(i - length, i):
                if arr[k] is not None:
                    tot += 1
                    if arr[k] <= cur:
                        cnt += 1
            if tot > 0:
                out[i] = 100.0 * cnt / tot
        return out

    def lin_slope(ys):
        w = len(ys); xm = (w - 1) / 2.0; ym = sum(ys) / w
        sxy = sum((j - xm) * (ys[j] - ym) for j in range(w))
        sxx = sum((j - xm) ** 2 for j in range(w))
        return (sxy / sxx) if sxx > 0 else 0.0

    def r2_at(i, w):
        ys = C[i - w + 1:i + 1]; xm = (w - 1) / 2.0; ym = sum(ys) / w
        sxy = sum((j - xm) * (ys[j] - ym) for j in range(w))
        sxx = sum((j - xm) ** 2 for j in range(w))
        syy = sum((y - ym) ** 2 for y in ys)
        return min(sxy * sxy / (sxx * syy), 1.0) if syy > 0 else 0.0

    s7 = sma(C, 7); s65 = sma(C, 65)
    ravi = [None] * n
    for i in range(n):
        if s7[i] is not None and s65[i] not in (None, 0):
            ravi[i] = 100 * abs(s7[i] - s65[i]) / abs(s65[i])
    raviS = percentrank(ravi, nlen)
    erS = [None] * n; conS = [None] * n; vslope = [None] * n; rsqS = [None] * n
    for i in range(qlen, n):
        travel = sum(abs(C[k] - C[k - 1]) for k in range(i - qlen + 1, i + 1))
        net = abs(C[i] - C[i - qlen])
        erS[i] = (100 * net / travel) if travel > 0 else 0.0
        up = sum(1 for k in range(i - qlen + 1, i + 1) if C[k] > C[k - 1])
        dn = sum(1 for k in range(i - qlen + 1, i + 1) if C[k] < C[k - 1])
        conS[i] = 100 * abs(up - dn) / qlen
        a = ATR[i]
        if a and a > 0:
            vslope[i] = abs(lin_slope(C[i - qlen + 1:i + 1])) / a
        rsqS[i] = 100 * r2_at(i, qlen)
    slopeS = percentrank(vslope, nlen)
    raw = [None] * n
    for i in range(n):
        comps = [raviS[i], erS[i], conS[i], rsqS[i], slopeS[i]]
        if None not in comps:
            raw[i] = sum(comps) / 5.0
    a = 2.0 / (smooth + 1); prev = None; last = None
    for i in range(n):
        if raw[i] is None:
            continue
        prev = raw[i] if prev is None else a * raw[i] + (1 - a) * prev
        last = prev
    return last


def allows(ctx, mode, config):
    """True = ENTRY allowed; False = blocked (ranging). FAILS OPEN on warm-up / missing data."""
    mode = str(mode or "OFF").upper()
    if mode == "OFF":
        return True
    bars = ctx.bars_at("M5", NEED_BARS)
    if not bars:
        return True
    if mode == "RWI":
        v = rwi_value(bars)
        if v is None:
            return True
        thr = float(getattr(config, "CHOP_RWI_MIN", 1.0) or 1.0)
        return v >= thr
    if mode == "TQC":
        v = tqc_value(bars)
        if v is None:
            return True
        thr = float(getattr(config, "CHOP_TQC_MIN", 55.0) or 55.0)
        return v >= thr
    return True   # unknown mode -> don't gate
