"""
Strategy — "Elder Ratchet Ride (flip + lock)"

A single-position, always-in TREND FLIP whose ENTRY is the LuxAlgo "Elder SafeZone
Stop" AUTO stop-and-reverse, and whose EXIT is a RATCHET LOCK (arm + give-back).

  ENTRY (Elder SafeZone AUTO, on M5):
    • Long trail  = prevLow  - k * avg(adverse penetration over LEN bars, penetrating-
                    bars-only), ratcheting UP; short mirrors.
    • FLIP when price crosses the active trail → flip direction (close old, open opposite).
      Two trigger modes (ELDER_INTRABAR):
        - OFF (default): CONFIRMED-CLOSE — flip only when a COMPLETED M5 bar closes
          through the trail (non-repainting; enter on the next cycle).
        - ON: INTRABAR — flip the moment the LIVE price crosses the trail (the trail
          level itself is still a stable completed-bar value, so this is an earlier
          entry at a better price, NOT a repainting signal). Runs on the ~1s engine loop.

  EXIT (RATCHET LOCK, ATR14 price units — manages its own, NOT the dashboard basket):
    • Ride UNTRAILED until +ARM × ATR in profit, then lock GIVE × ATR behind the peak
      (ratcheting). Also reverses on the opposite flip.

  DAY FILTER (ELDER_THU_FRI_ONLY, default False = all days): when True, only ENTER on
    Thursday & Friday (UTC).

VALIDATION (120d XAUUSDm real-tick replay, 0.01 lot, k 3.0 / arm 3.0 / give 1.5):
  All-days CLOSE ≈ +$633 PF 1.11 (3/4 quarters); INTRABAR ≈ +$688 PF 1.10 (4/4 quarters,
  lower drawdown) in a per-TICK sim — but the live loop acts once/second, so the real
  intrabar edge may be smaller. PROMISING, NOT PROVEN — recency-leaning, edgeless flip
  entry. DEMO / forward-test ONLY, do NOT scale lots; weaker/unproven vs Signal Forge.

CONFIG: ELDER_K, ELDER_LEN, ELDER_ARM, ELDER_GIVE, ELDER_INTRABAR (bool), ELDER_THU_FRI_ONLY (bool).

ENTRY FILTER (loop-discovered, tick-validated 2026-12-22 — all parts default OFF, so the
  base strategy is UNCHANGED until enabled):
    ELDER_HTF_FILTER (bool)  — require last-confirmed M15 close>EMA20(M15) AND H1 close>EMA20(H1)
                               to agree with the flip direction.
    ELDER_SLOPE_MIN  (float) — require (M5 close − close[20]) / ATR14 ≥ +this for longs,
                               ≤ −this for shorts (0 = off).
    ELDER_SESS_START / ELDER_SESS_END (int UTC hours) — only ENTER inside [start, end);
                               leave either None for all-hours.
  VALIDATED PRESET (49.4M real-tick replay, Jul–Dec 2026): HTF on + SLOPE_MIN 0.10 + SESS 6→18
    = PF 1.41 (IS 1.35 / OOS 1.55), net +$392, maxDD −$128 over 230 trades — vs the UNFILTERED
    base at PF 1.01 / −$533 DD on the same window. It transferred from the loop's bar backtest
    (1.37/1.43) almost 1:1 because Elder holds ~1h. Session is the backbone; each part earns its
    place (ablations all worse). STILL one window + baseline decayed — DEMO / forward-test ONLY.
"""

import datetime

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class ElderRatchet(GridBasketScalp):
    key = "elder_ratchet"
    name = "Elder Ratchet Ride (flip + lock)"
    adx_min = 0            # no shared ADX gate — this is a standalone flip strategy
    description = ("Always-in trend flip: enter on the LuxAlgo Elder SafeZone AUTO "
                  "stop-and-reverse (M5), ride with a RATCHET LOCK (untrailed until "
                  "+ARM×ATR, then lock GIVE×ATR behind the peak) and reverse on the "
                  "opposite flip. Optional intrabar entry + Thu/Fri filter. Promising but "
                  "UNPROVEN (recency-leaning, edgeless flip entry) — demo / forward-test "
                  "only, do not scale lots.")

    # ── single position, always-in reverse (override the GridBasketScalp parent) ──
    max_trades       = 1
    burst_open       = 0
    manages_own_grid = True
    new_basket_delay = 0.0
    hedge            = False
    chop_key         = "CHOP_ELDER"   # optional trend-quality entry gate (ON/OFF, default OFF)
    chop_gauge       = "RWI"          # uses Random Walk Index (the gauge that helped in research)

    # ── fixed structure ──
    TF       = "M5"
    ATR_LEN  = 14
    NEED     = 400
    NEED_MIN = 120
    THU_FRI  = (3, 4)      # UTC weekday indices (Mon=0)

    def __init__(self, config):
        super().__init__(config)
        self._acted_flip_bar = None    # CLOSE mode: bar time of the flip we last OPENED on
        # intrabar persistent Elder state
        self._edir = None              # our live Elder direction (+1/-1/0)
        self._etrail = None            # our live trail level
        self._ebar = None              # last completed bar we ratcheted for
        self._acted_run = False        # True once we've opened (or skipped) the current flip run
        self._reset_pos()

    def _reset_pos(self):
        self._entry_atr = None         # ATR at entry (price units)
        self._peak = None              # best price since entry

    # ── knobs ──
    def _k(self):    return max(0.1, float(getattr(self.config, "ELDER_K", 3.0) or 3.0))
    def _len(self):  return max(2, int(getattr(self.config, "ELDER_LEN", 20) or 20))
    def _arm(self):  return max(0.1, float(getattr(self.config, "ELDER_ARM", 3.0) or 3.0))
    def _give(self): return max(0.1, float(getattr(self.config, "ELDER_GIVE", 1.5) or 1.5))
    def _intrabar(self):     return bool(getattr(self.config, "ELDER_INTRABAR", False))
    def _thu_fri_only(self): return bool(getattr(self.config, "ELDER_THU_FRI_ONLY", False))

    # ── entry filter (loop-validated preset; every part defaults OFF) ──
    def _htf_filter(self): return bool(getattr(self.config, "ELDER_HTF_FILTER", False))
    def _slope_min(self):  return max(0.0, float(getattr(self.config, "ELDER_SLOPE_MIN", 0.0) or 0.0))
    def _session(self):
        s = getattr(self.config, "ELDER_SESS_START", None); e = getattr(self.config, "ELDER_SESS_END", None)
        if s is None or e is None: return None
        s = int(s); e = int(e)
        if s < 0 or e < 0: return None          # -1 (or None) on either end = all hours
        return (s, e)

    def _is_thu_fri(self, ctx):
        t = getattr(getattr(ctx, "tick", None), "time", None)
        if t is None:
            return True                # fail-open if no tick time
        return datetime.datetime.utcfromtimestamp(int(t)).weekday() in self.THU_FRI

    @staticmethod
    def _ema(bars, n):
        if not bars or len(bars) < n:
            return None
        v = [b["close"] for b in bars]; a = 2.0 / (n + 1); s = sum(v[:n]) / n
        for i in range(n, len(v)):
            s = a * v[i] + (1 - a) * s
        return s

    def _entry_filter_ok(self, ctx, direction):
        """Loop-validated entry gate (each part default OFF). direction: +1 long / -1 short.
        HTF agreement (M15 & H1 close vs EMA20) + ATR-normalized M5 slope + UTC session window.
        Fail-CLOSED while a required input is warming up (matches the backtest: na → no entry)."""
        if self._htf_filter():
            m15 = ctx.bars_at("M15", 30); h1 = ctx.bars_at("H1", 30)
            e15 = self._ema(m15, 20); e1 = self._ema(h1, 20)
            if e15 is None or e1 is None:
                return False
            c15 = m15[-1]["close"]; c1 = h1[-1]["close"]
            if direction > 0 and not (c15 > e15 and c1 > e1): return False
            if direction < 0 and not (c15 < e15 and c1 < e1): return False
        smin = self._slope_min()
        if smin > 0:
            m5 = ctx.bars_at(self.TF, 30)
            if not m5 or len(m5) < 21:
                return False
            atr = self._atr_from_bars(m5, 14)
            if not atr or atr <= 0:
                return False
            slope = (m5[-1]["close"] - m5[-21]["close"]) / atr
            if direction > 0 and slope < smin: return False
            if direction < 0 and slope > -smin: return False
        sess = self._session()
        if sess is not None:
            t = getattr(getattr(ctx, "tick", None), "time", None)
            if t is not None:
                hr = (int(t) // 3600) % 24; s, e = sess
                inwin = (s <= hr < e) if s <= e else (hr >= s or hr < e)
                if not inwin:
                    return False
        return True

    # ── Elder SafeZone AUTO state machine over the completed-bar window ──
    def _elder(self, ctx):
        """Returns (dir_now, dir_prev, flip_bar, atr, trail_now, longRaw_last, shortRaw_last,
        last_bar_time). CLOSE-triggered state. No look-ahead (completed bars only)."""
        bars = ctx.bars_at(self.TF, self.NEED)
        if not bars or len(bars) < self.NEED_MIN:
            return (0, 0, None, None, None, None, None, None)
        H = [b["high"] for b in bars]; L = [b["low"] for b in bars]
        C = [b["close"] for b in bars]; T = [b["time"] for b in bars]
        n = len(C); length = self._len(); k = self._k()

        penL = [0.0] * n; penS = [0.0] * n
        for i in range(1, n):
            penL[i] = L[i - 1] - L[i] if L[i - 1] > L[i] else 0.0
            penS[i] = H[i] - H[i - 1] if H[i] > H[i - 1] else 0.0
        avgL = [None] * n; avgS = [None] * n; heldL = heldS = None
        for i in range(n):
            lo = i - length + 1
            if lo < 0: lo = 0
            sL = cL = 0.0; sS = cS = 0.0
            for j in range(lo, i + 1):
                if penL[j] > 0: sL += penL[j]; cL += 1
                if penS[j] > 0: sS += penS[j]; cS += 1
            if cL: heldL = sL / cL
            if cS: heldS = sS / cS
            avgL[i] = heldL; avgS[i] = heldS

        direction = 0; trail = None; dirs = [0] * n
        longRaw = shortRaw = None
        for i in range(1, n):
            longRaw  = (L[i - 1] - k * avgL[i]) if avgL[i] is not None else None
            shortRaw = (H[i - 1] + k * avgS[i]) if avgS[i] is not None else None
            prev = trail; trig = C[i]
            if direction == 0:
                if longRaw is not None:
                    direction = 1; trail = longRaw
            elif direction == 1:
                if prev is not None and trig < prev:
                    direction = -1; trail = shortRaw
                else:
                    trail = longRaw if prev is None else (prev if longRaw is None else max(longRaw, prev))
            else:
                if prev is not None and trig > prev:
                    direction = 1; trail = longRaw
                else:
                    trail = shortRaw if prev is None else (prev if shortRaw is None else min(shortRaw, prev))
            dirs[i] = direction

        dir_now = dirs[-1]; dir_prev = dirs[-2]
        flip_bar = T[-1] if (dir_now != dir_prev and dir_now != 0) else None
        atr_now = self._atr_from_bars(bars, self.ATR_LEN)
        return (dir_now, dir_prev, flip_bar, atr_now, trail, longRaw, shortRaw, T[-1])

    def signal(self, ctx):
        if self._intrabar() and self._edir:
            return "BUY" if self._edir > 0 else "SELL"
        d = self._elder(ctx)[0]
        return "BUY" if d > 0 else "SELL" if d < 0 else None

    # ── ratchet-lock exit shared by both modes (returns a CLOSE Decision or None) ──
    def _ratchet_exit(self, ctx, d, entry, atr):
        arm = self._arm(); give = self._give()
        if d > 0:
            px = ctx.bid
            if px > self._peak: self._peak = px
            if (self._peak - entry) >= arm * atr and px <= self._peak - give * atr:
                self._reset_pos(); return Decision.close("ratchet lock")
        else:
            px = ctx.ask
            if px < self._peak: self._peak = px
            if (entry - self._peak) >= arm * atr and px >= self._peak + give * atr:
                self._reset_pos(); return Decision.close("ratchet lock")
        return None

    def _open_dir(self, ctx, direction):
        """Apply the entry filter + Thu/Fri gate, then open (or hold)."""
        if not self._entry_filter_ok(ctx, direction):
            return Decision.hold("entry filter blocked"), False
        if self._thu_fri_only() and not self._is_thu_fri(ctx):
            return Decision.hold("off-day (Thu/Fri only)"), False
        return Decision.open("BUY" if direction > 0 else "SELL", self.lot_for(1)), True

    # ── main loop ──
    def evaluate(self, ctx):
        dir_now, dir_prev, flip_bar, atr_now, trail_now, longRaw, shortRaw, lb = self._elder(ctx)
        if self._intrabar():
            return self._eval_intrabar(ctx, dir_now, atr_now, trail_now, longRaw, shortRaw, lb)
        return self._eval_close(ctx, dir_now, flip_bar, atr_now)

    # ---- CONFIRMED-CLOSE mode (default) ----
    def _eval_close(self, ctx, dir_now, flip_bar, atr_now):
        if ctx.count:
            d = 1 if ctx.direction == "BUY" else -1
            entry = float(ctx.positions[0].price_open)
            if self._entry_atr is None:
                if atr_now is None or atr_now <= 0:
                    return Decision.hold("ATR warming up")
                self._entry_atr = atr_now; self._peak = entry
            if dir_now != 0 and dir_now != d:
                self._reset_pos(); return Decision.close("elder flip")
            ex = self._ratchet_exit(ctx, d, entry, self._entry_atr)
            if ex is not None: return ex
            return Decision.hold(f"riding {ctx.direction} {ctx.pnl:+.1f}")

        self._reset_pos()
        if dir_now == 0:
            return Decision.hold("Elder warming up")
        if flip_bar is None:
            return Decision.hold(f"Elder {'BUY' if dir_now > 0 else 'SELL'} — waiting for a flip")
        if self._acted_flip_bar == flip_bar:
            return Decision.hold("already entered this flip")
        self._acted_flip_bar = flip_bar
        dec, opened = self._open_dir(ctx, dir_now)
        return dec

    # ---- INTRABAR mode ----
    def _eval_intrabar(self, ctx, cdir, atr_now, ctrail, longRaw, shortRaw, lb):
        if lb is None or cdir == 0:
            return Decision.hold("Elder warming up")
        # warm-start (or after a restart): adopt the committed state, wait for the next flip
        if self._edir is None:
            self._edir = cdir; self._etrail = ctrail; self._ebar = lb; self._acted_run = True
        # bar-close ratchet (once per new completed bar)
        if lb != self._ebar:
            self._ebar = lb
            if self._edir == 1 and longRaw is not None:
                self._etrail = longRaw if self._etrail is None else max(self._etrail, longRaw)
            elif self._edir == -1 and shortRaw is not None:
                self._etrail = shortRaw if self._etrail is None else min(self._etrail, shortRaw)
        # intrabar flip: the LIVE price crosses the (stable, completed-bar) trail
        if self._etrail is not None:
            if self._edir == 1 and ctx.bid < self._etrail:
                self._edir = -1
                self._etrail = shortRaw if shortRaw is not None else self._etrail
                self._acted_run = False
            elif self._edir == -1 and ctx.ask > self._etrail:
                self._edir = 1
                self._etrail = longRaw if longRaw is not None else self._etrail
                self._acted_run = False

        if ctx.count:
            d = 1 if ctx.direction == "BUY" else -1
            entry = float(ctx.positions[0].price_open)
            if self._entry_atr is None:
                if atr_now is None or atr_now <= 0:
                    return Decision.hold("ATR warming up")
                self._entry_atr = atr_now; self._peak = entry
            if self._edir != 0 and self._edir != d:
                self._reset_pos(); return Decision.close("elder flip")
            ex = self._ratchet_exit(ctx, d, entry, self._entry_atr)
            if ex is not None: return ex
            return Decision.hold(f"riding {ctx.direction} {ctx.pnl:+.1f}")

        self._reset_pos()
        if self._acted_run:
            return Decision.hold(f"Elder {'BUY' if self._edir > 0 else 'SELL'} — waiting for a flip")
        dec, opened = self._open_dir(ctx, self._edir)
        self._acted_run = True             # consume this flip whether we opened or skipped (off-day)
        return dec

    def _filter_desc(self):
        parts = []
        if self._htf_filter(): parts.append("M15&H1 EMA20 agreement")
        if self._slope_min() > 0: parts.append(f"M5 slope/ATR14 ≥ {self._slope_min():g}")
        s = self._session()
        if s is not None: parts.append(f"session {s[0]:02d}:00–{s[1]:02d}:00 UTC")
        return " + ".join(parts) if parts else "off (take every flip)"

    def params(self):
        return {
            "ENTRY": f"Elder SafeZone AUTO flip (len {self._len()}, k {self._k():g}) on M5 — "
                     + ("INTRABAR (live price crosses the trail)" if self._intrabar()
                        else "CONFIRMED-CLOSE (M5 bar close through the trail)"),
            "FILTER": self._filter_desc(),
            "EXIT": f"ratchet lock: ride untrailed to +{self._arm():g}×ATR14, then lock {self._give():g}×ATR behind the peak; reverse on opposite flip; manages its own exit (NOT the dashboard basket controls)",
            "DAYS": "Thu & Fri only (UTC)" if self._thu_fri_only() else "ALL days / all hours",
            "LOT": self.lot_for(1),
            "SAFETY": "demo / forward-test — promising but UNPROVEN (recency-leaning, edgeless flip entry); do NOT scale lots",
        }
