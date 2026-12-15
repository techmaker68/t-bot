"""
Strategy — "Elder Ratchet Ride (flip + lock)"

A single-position, always-in TREND FLIP whose ENTRY is the LuxAlgo "Elder SafeZone
Stop" AUTO stop-and-reverse, and whose EXIT is a RATCHET LOCK (arm + give-back) on top
of the Elder flip. This is the config session-research turned up on gold:

  ENTRY (Elder SafeZone AUTO, on completed M5 bars):
    • Long trail  = prevLow  - k * avg(adverse penetration over LEN bars, penetrating-
                    bars-only), ratcheting UP (never lowered).
    • Short trail = prevHigh + k * avg(upside penetration), ratcheting DOWN.
    • FLIP: when the bar CLOSE crosses the active trail, flip direction (close the old
      side, open the opposite). Always-in. Entry is taken ON a flip (one per flip).

  EXIT (RATCHET LOCK, ATR(14) price units — manages its own, NOT the dashboard basket):
    • Ride UNTRAILED until the trade is +ARM x ATR in profit (give the trend room early).
    • Then lock a stop GIVE x ATR behind the best price, ratcheting (never loosens) — so
      once a ride is meaningfully green it is progressively protected, locking in at
      least (ARM - GIVE) x ATR.
    • Also exits on the opposite Elder flip (the reverse), whichever comes first.
  The ratchet lock is the lever: it banks the give-back that Elder's LATE flip exit would
  otherwise forfeit (the flip only fires after price has already reversed through the
  trail). A plain from-entry chandelier trail HURTS (caps the fat tail); the arm-then-lock
  helps here precisely because Elder's native exit is leaky.

VALIDATION (session research, XAUUSD 0.01 lot, 120d real-tick replay with spread):
  All-days, k 3.0, arm 3.0 / give 1.5 ATR = net ≈ +$633, PF ≈ 1.11, positive in BOTH
  walk-forward halves. HONEST CAVEAT: the 4-quarter stress was only 3/4 with the most
  recent quarter carrying it — the edge is RECENCY-LEANING and the entry is an edgeless
  always-in flip harvesting give-back. PROMISING, NOT PROVEN. DEMO / forward-test ONLY,
  do NOT scale lots; weaker / unproven vs the Signal Forge Thu/Fri edge.

CONFIG knobs (default to the validated values): ELDER_K, ELDER_LEN, ELDER_ARM, ELDER_GIVE.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class ElderRatchet(GridBasketScalp):
    key = "elder_ratchet"
    name = "Elder Ratchet Ride (flip + lock)"
    adx_min = 0            # no shared ADX gate — this is a standalone flip strategy
    description = ("Always-in trend flip: enter on the LuxAlgo Elder SafeZone AUTO "
                  "stop-and-reverse (M5), ride with a RATCHET LOCK (untrailed until "
                  "+ARM×ATR, then lock GIVE×ATR behind the peak) and reverse on the "
                  "opposite flip. All days / all hours. Promising but UNPROVEN "
                  "(recency-leaning, edgeless flip entry) — demo / forward-test only, "
                  "do not scale lots.")

    # ── single position, always-in reverse (override the GridBasketScalp parent) ──
    max_trades       = 1
    burst_open       = 0
    manages_own_grid = True
    new_basket_delay = 0.0
    hedge            = False

    # ── fixed structure ──
    TF       = "M5"
    ATR_LEN  = 14
    NEED     = 400         # completed M5 bars pulled (ample warmup for the flip state machine)
    NEED_MIN = 120

    def __init__(self, config):
        super().__init__(config)
        self._acted_flip_bar = None    # bar time of the flip we last OPENED on (survives a reverse)
        self._reset_pos()

    def _reset_pos(self):
        self._entry_atr = None         # ATR at entry, in price units (for arm / give-back)
        self._peak = None              # best price reached since entry

    # ── knobs (default to the validated config) ──
    def _k(self):    return max(0.1, float(getattr(self.config, "ELDER_K", 3.0) or 3.0))
    def _len(self):  return max(2, int(getattr(self.config, "ELDER_LEN", 20) or 20))
    def _arm(self):  return max(0.1, float(getattr(self.config, "ELDER_ARM", 3.0) or 3.0))
    def _give(self): return max(0.1, float(getattr(self.config, "ELDER_GIVE", 1.5) or 1.5))

    # ── Elder SafeZone AUTO state machine over the completed-bar window ──
    def _elder(self, ctx):
        """Returns (dir_now, dir_prev, flip_bar_time, atr_now). dir in {+1,-1,0}; flip_bar_time
        is the last completed bar's time IFF a flip printed on it, else None. No look-ahead."""
        bars = ctx.bars_at(self.TF, self.NEED)
        if not bars or len(bars) < self.NEED_MIN:
            return (0, 0, None, None)
        H = [b["high"] for b in bars]; L = [b["low"] for b in bars]
        C = [b["close"] for b in bars]; T = [b["time"] for b in bars]
        n = len(C); length = self._len(); k = self._k()

        penL = [0.0] * n; penS = [0.0] * n
        for i in range(1, n):
            penL[i] = L[i - 1] - L[i] if L[i - 1] > L[i] else 0.0
            penS[i] = H[i] - H[i - 1] if H[i] > H[i - 1] else 0.0
        # rolling avg over last `length` bars, penetrating-bars-only, hold previous when none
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
        return (dir_now, dir_prev, flip_bar, atr_now)

    def signal(self, ctx):
        d = self._elder(ctx)[0]
        return "BUY" if d > 0 else "SELL" if d < 0 else None

    # ── main loop ──
    def evaluate(self, ctx):
        dir_now, dir_prev, flip_bar, atr_now = self._elder(ctx)

        # ----- manage an open ride -----
        if ctx.count:
            d = 1 if ctx.direction == "BUY" else -1
            entry = float(ctx.positions[0].price_open)
            if self._entry_atr is None:            # first manage cycle for this position
                if atr_now is None or atr_now <= 0:
                    return Decision.hold("ATR warming up")
                self._entry_atr = atr_now
                self._peak = entry
            atr = self._entry_atr; arm = self._arm(); give = self._give()

            # 1) opposite Elder flip -> close (the reverse opens next cycle)
            if dir_now != 0 and dir_now != d:
                self._reset_pos()
                return Decision.close("elder flip")

            # 2) ratchet lock: untrailed until +arm*ATR, then lock give*ATR behind the peak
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

            return Decision.hold(f"riding {ctx.direction} {ctx.pnl:+.1f}")

        # ----- flat: enter on a fresh Elder flip -----
        self._reset_pos()
        if dir_now == 0:
            return Decision.hold("Elder warming up")
        if flip_bar is None:
            return Decision.hold(f"Elder {'BUY' if dir_now > 0 else 'SELL'} — waiting for a flip")
        if self._acted_flip_bar == flip_bar:
            return Decision.hold("already entered this flip")
        self._acted_flip_bar = flip_bar
        return Decision.open("BUY" if dir_now > 0 else "SELL", self.lot_for(1))

    def params(self):
        return {
            "ENTRY": f"Elder SafeZone AUTO flip (len {self._len()}, k {self._k():g}) on M5 — always-in, enter on each flip",
            "EXIT": f"ratchet lock: ride untrailed to +{self._arm():g}×ATR14, then lock {self._give():g}×ATR behind the peak; reverse on opposite flip; manages its own exit (NOT the dashboard basket controls)",
            "DAYS": "ALL days / all hours",
            "LOT": self.lot_for(1),
            "SAFETY": "demo / forward-test — promising but UNPROVEN (recency-leaning, edgeless flip entry); do NOT scale lots",
        }
