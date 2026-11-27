"""Breakout Probability (faithful port of Zeiierman's "Breakout Probability (Expo)" Pine v5).

Historical CONDITIONAL probability, not a signal: for every past bar it asks — GIVEN the previous
candle's colour (green = close>open, red = close<open) — how often did THIS candle's HIGH reach
prev_high + i·(perc% of close), and how often did its LOW reach prev_low - i·(perc% of close), for
levels i = 0..levels-1. The result is those running frequencies plus a win/loss "profitability" of
always betting the higher-probability side.

Matches the Pine exactly: condition on the PREVIOUS bar's colour; step = CURRENT bar's close ·
perc/100; counts accumulate over the whole series; dojis (close==open) count in neither total.
Completed bars only -> no look-ahead, so it is faithful live and in backtest.
"""


def compute_breakout_prob(bars, perc=1.0, levels=5):
    """bars: list of {"open","high","low","close"}, OLDEST -> NEWEST, completed bars.
    Returns a dict (see keys at the bottom). Needs >= 2 bars; fewer -> zeros."""
    levels = max(1, int(levels))
    ghh = [0] * levels; gll = [0] * levels      # green: high-hit / low-hit per level
    rhh = [0] * levels; rll = [0] * levels      # red:   high-hit / low-hit per level
    gtotal = 0; rtotal = 0
    W = 0; L = 0                                 # profitability of betting the higher-prob side

    for t in range(1, len(bars)):
        prev = bars[t - 1]; cur = bars[t]
        green = prev["close"] > prev["open"]
        red = prev["close"] < prev["open"]
        if green: gtotal += 1
        elif red: rtotal += 1
        step = cur["close"] * (perc / 100.0)
        for i in range(levels):
            x = step * i
            hh = cur["high"] >= prev["high"] + x
            ll = cur["low"] <= prev["low"] - x
            if green:
                if hh: ghh[i] += 1
                if ll: gll[i] += 1
            elif red:
                if hh: rhh[i] += 1
                if ll: rll[i] += 1
        # Backtest: bet the higher level-0 probability side (up=prev high, down=prev low),
        # then check whether THIS bar reached it. Pine's ternary routes doji -> the red branch.
        if green:
            a = (ghh[0] / gtotal) if gtotal else 0.0
            b = (gll[0] / gtotal) if gtotal else 0.0
        else:
            a = (rhh[0] / rtotal) if rtotal else 0.0
            b = (rll[0] / rtotal) if rtotal else 0.0
        v_up = a >= b                            # predict an up-break (reach prev high)
        if v_up:
            W, L = (W + 1, L) if cur["high"] >= prev["high"] else (W, L + 1)
        else:
            W, L = (W + 1, L) if cur["low"] <= prev["low"] else (W, L + 1)

    def pct(cnt, tot):
        return round(cnt / tot * 100, 2) if tot else 0.0
    green_up = [pct(ghh[i], gtotal) for i in range(levels)]
    green_dn = [pct(gll[i], gtotal) for i in range(levels)]
    red_up = [pct(rhh[i], rtotal) for i in range(levels)]
    red_dn = [pct(rll[i], rtotal) for i in range(levels)]

    last = bars[-1] if bars else {"open": 0, "high": 0, "low": 0, "close": 0}
    side = "green" if last["close"] > last["open"] else ("red" if last["close"] < last["open"] else "doji")
    up = green_up if side == "green" else red_up         # doji -> red branch, mirrors Pine
    dn = green_dn if side == "green" else red_dn
    bias = "BULLISH" if (up[0] if up else 0) >= (dn[0] if dn else 0) else "BEARISH"
    step_now = last["close"] * (perc / 100.0)
    up_levels = [round(last["high"] + step_now * i, 5) for i in range(levels)]
    dn_levels = [round(last["low"] - step_now * i, 5) for i in range(levels)]
    profitability = round(W / (W + L) * 100, 2) if (W + L) else 0.0

    return {
        "levels": levels, "perc": perc, "side": side, "bias": bias,
        "up": up, "dn": dn,                       # side-appropriate probs to DISPLAY (per level)
        "green_up": green_up, "green_dn": green_dn, "red_up": red_up, "red_dn": red_dn,
        "up_levels": up_levels, "dn_levels": dn_levels,   # price of each level for the current bar
        "green_count": gtotal, "red_count": rtotal, "samples": gtotal + rtotal,
        "win": W, "loss": L, "profitability": profitability,
    }


if __name__ == "__main__":
    # --- self-test: a hand-checkable 4-bar series (levels=2, perc=1.0) ---
    # bars (o,h,l,c): b0 green(1->2), b1 green(2->3) high breaks b0, b2 red(3->2), b3 ...
    B = [
        {"open": 1.0, "high": 2.2, "low": 0.9, "close": 2.0},   # b0: green (c>o)
        {"open": 2.0, "high": 3.5, "low": 1.9, "close": 3.0},   # b1: prev(b0) green; high 3.5 >= b0.high 2.2
        {"open": 3.0, "high": 3.1, "low": 1.5, "close": 2.0},   # b2: prev(b1) green; low 1.5 <= b1.low 1.9
        {"open": 2.0, "high": 2.1, "low": 1.0, "close": 1.5},   # b3: prev(b2) red;  low 1.0 <= b2.low 1.5
    ]
    r = compute_breakout_prob(B, perc=1.0, levels=2)
    # Walk it by hand (level 0, x=0 => hh = cur.high>=prev.high, ll = cur.low<=prev.low):
    #  t1 prev b0 GREEN: gtotal=1; hh? 3.5>=2.2 yes -> ghh0=1; ll? 1.9<=0.9 no
    #  t2 prev b1 GREEN: gtotal=2; hh? 3.1>=3.5 no;    ll? 1.5<=1.9 yes -> gll0=1
    #  t3 prev b2 RED:   rtotal=1; hh? 2.1>=3.1 no;    ll? 1.0<=1.5 yes -> rll0=1
    # => green_up[0]=1/2=50.0, green_dn[0]=1/2=50.0, red_up[0]=0.0, red_dn[0]=100.0
    assert r["green_up"][0] == 50.0, r["green_up"]
    assert r["green_dn"][0] == 50.0, r["green_dn"]
    assert r["red_up"][0] == 0.0, r["red_up"]
    assert r["red_dn"][0] == 100.0, r["red_dn"]
    assert r["green_count"] == 2 and r["red_count"] == 1, (r["green_count"], r["red_count"])
    # last bar b3: close1.5<open2.0 => red side -> up=red_up, dn=red_dn; bias: 0.0>=100.0? no -> BEARISH
    assert r["side"] == "red" and r["bias"] == "BEARISH", (r["side"], r["bias"])
    print("self-test PASS:", {k: r[k] for k in ("green_up", "green_dn", "red_up", "red_dn", "side", "bias", "profitability")})
