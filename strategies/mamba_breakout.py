"""
Strategy — "Mamba 1-min Breakout (5m bias)"

A mechanized version of the retail "MambaFx 1-minute scalping" method, built so it can be
run and judged objectively (the video is discretionary). Positive-skew by design: small
stop, bigger target / ride to reversal.

HOW IT TRADES
  DIRECTION (5-minute bias): bullish when the 5m close is ABOVE SMA20(5m) and the SMA is
    RISING; bearish when below and falling; else no bias (sit out).
  ENTRY (1-minute breakout): on a COMPLETED 1m bar, BUY when the bias is bullish AND the
    bar closes above the highest high of the prior MAMBA_K bars (resistance break); SELL on
    the mirror (close below the prior-K low) in a bearish bias. One position at a time.
  STOP: tight, MAMBA_STOP_ATR x ATR(14,1m) from entry.
  EXIT (MAMBA_EXIT_MODE — the selectable part):
     'rr'   -> fixed target at MAMBA_RR x stop distance only.
     'ride' -> no fixed target; exit on the OPPOSITE 1m breakout (ride the move).
     'both' -> whichever comes first, the RR target OR the opposite breakout (default).
    The stop always applies. Live, the stop/target are checked every tick (accurate); the
    opposite-breakout is checked on each new completed 1m bar.

HONEST NOTE — tick-replay over 3 months (gold) puts every exit/ filter variant at PF ~1.0-
  1.05 (a BREAKEVEN ceiling): the 1m breakout has no directional edge (win ~20-28%), the RR
  geometry does the work, and it trades ~25-35x/day so real (wider) breakout-bar spreads make
  it a slight net loser live. It is NOT a validated edge like DI Live Cross Recovery (PF 1.39).
  Demo only; 0.01 lot. The bot's own bar-backtest can't see intrabar stop/target order —
  judge it by LIVE or tick-replay, not the Backtest tab.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class MambaBreakout(GridBasketScalp):
    key = "mamba_breakout"
    name = "Mamba 1-min Breakout (5m bias)"
    max_trades = 1
    burst_open = 0
    base_lot = None            # None -> config.LOT (0.01)
    basket_stop = -1e9         # no baked basket stop; this strategy manages its own price stop
    chop_key = "CHOP_MAMBA"    # optional trend-quality entry gate (ON/OFF, default OFF)
    chop_gauge = "TQC"         # uses Trend-quality Composite (the gauge that turned it positive in research)
    description = ("Mechanized 1-min breakout: 5m trend bias + 1m prior-K breakout entry, "
                   "tight ATR stop, and a SELECTABLE exit (RR target / ride to opposite "
                   "breakout / both). Positive-skew but a breakeven ceiling in testing — "
                   "demo only.")

    # ---- config knobs ----
    def _bias_tf(self):   return str(getattr(self.config, "MAMBA_BIAS_TF", "M5") or "M5").upper()
    def _entry_tf(self):  return str(getattr(self.config, "MAMBA_ENTRY_TF", "M1") or "M1").upper()
    def _K(self):         return max(3, int(getattr(self.config, "MAMBA_K", 15) or 15))
    def _stop_atr(self):  return max(0.1, float(getattr(self.config, "MAMBA_STOP_ATR", 1.5) or 1.5))
    def _rr(self):        return max(0.5, float(getattr(self.config, "MAMBA_RR", 4.0) or 4.0))
    def _exit_mode(self):
        m = str(getattr(self.config, "MAMBA_EXIT_MODE", "both") or "both").lower().strip()
        return m if m in ("rr", "ride", "both") else "both"

    # ---- morning session window, in Pakistan time (PKT = UTC+5) ----
    def _start_hour(self): return int(getattr(self.config, "MAMBA_START_HOUR", 8))
    def _flat_hour(self):  return int(getattr(self.config, "MAMBA_FLAT_HOUR", 14))
    def _in_window(self, now):
        """True while the PKT clock is in [start, flat). start=0 & flat>=24 -> all hours.
        None time -> fail open (trade)."""
        if now is None:
            return True
        s = self._start_hour(); e = self._flat_hour()
        if s <= 0 and e >= 24:
            return True
        ph = ((int(now) // 3600) + 5) % 24
        return s <= ph < e

    def __init__(self, config):
        super().__init__(config)
        self._dir = 0            # +1 long / -1 short while in a position
        self._stop = 0.0         # price-level stop
        self._tgt = 0.0          # price-level target
        self._last_m1 = None     # time of the last completed 1m bar we acted on (1 eval/bar)

    def _bias(self, ctx):
        bars = ctx.bars_at(self._bias_tf(), 25)
        if not bars or len(bars) < 24:
            return 0
        cl = [b["close"] for b in bars]
        sma_now = sum(cl[-20:]) / 20.0
        sma_old = sum(cl[-23:-3]) / 20.0
        c = cl[-1]
        if c > sma_now and sma_now > sma_old:
            return 1
        if c < sma_now and sma_now < sma_old:
            return -1
        return 0

    def _levels(self, ctx):
        """(last completed 1m bar, prior-K high, prior-K low) or None while warming up."""
        K = self._K()
        bars = ctx.bars_at(self._entry_tf(), K + 1)
        if not bars or len(bars) < K + 1:
            return None
        prior = bars[-(K + 1):-1]
        return bars[-1], max(b["high"] for b in prior), min(b["low"] for b in prior)

    def evaluate(self, ctx):
        mode = self._exit_mode()

        # ---- session window (PKT): outside it, force-flat and open nothing ----
        now = getattr(getattr(ctx, "tick", None), "time", None)
        if not self._in_window(now):
            if ctx.count:
                self._dir = 0
                return Decision.close("session end")
            return Decision.hold("outside session window")

        # ---- manage an open position ----
        if ctx.count:
            d = self._dir if self._dir else (1 if ctx.direction == "BUY" else -1)
            if d > 0:
                if ctx.bid <= self._stop:
                    self._dir = 0; return Decision.close("stop")
                if mode in ("rr", "both") and ctx.bid >= self._tgt:
                    self._dir = 0; return Decision.close("target")
            else:
                if ctx.ask >= self._stop:
                    self._dir = 0; return Decision.close("stop")
                if mode in ("rr", "both") and ctx.ask <= self._tgt:
                    self._dir = 0; return Decision.close("target")
            if mode in ("ride", "both"):
                lv = self._levels(ctx)
                if lv:
                    last, res, sup = lv
                    if last["time"] != self._last_m1:
                        self._last_m1 = last["time"]
                        if d > 0 and last["close"] < sup:
                            self._dir = 0; return Decision.close("opp break")
                        if d < 0 and last["close"] > res:
                            self._dir = 0; return Decision.close("opp break")
            return Decision.hold("riding")

        # ---- flat: one entry evaluation per NEW completed 1m bar ----
        lv = self._levels(ctx)
        if not lv:
            return Decision.hold("warming up")
        last, res, sup = lv
        if last["time"] == self._last_m1:
            return Decision.hold("waiting for a new 1m bar")
        self._last_m1 = last["time"]
        bias = self._bias(ctx)
        d = 1 if (bias > 0 and last["close"] > res) else (-1 if (bias < 0 and last["close"] < sup) else 0)
        if d == 0:
            return Decision.hold("no breakout in bias direction")
        atr = self._atr_from_bars(ctx.bars_at(self._entry_tf(), 20), 14)
        if not atr or atr <= 0:
            return Decision.hold("no ATR yet")
        st = max(atr * self._stop_atr(), 0.10)
        px = ctx.ask if d > 0 else ctx.bid
        self._dir = d
        self._stop = px - d * st
        self._tgt = px + d * self._rr() * st
        return Decision.open("BUY" if d > 0 else "SELL", self.lot_for(1))

    def params(self):
        modes = {"rr": f"RR 1:{self._rr():g} target only",
                 "ride": "ride to opposite 1m breakout",
                 "both": f"RR 1:{self._rr():g} OR opposite breakout (whichever first)"}
        return {
            "MODE": "1-min breakout (positive-skew)",
            "BIAS": f"{self._bias_tf()} close vs SMA20 + slope",
            "ENTRY": f"{self._entry_tf()} close breaks prior-{self._K()}-bar high/low in bias dir",
            "STOP": f"{self._stop_atr():g} x ATR(14,{self._entry_tf()})",
            "EXIT": modes[self._exit_mode()],
            "SESSION": (f"{self._start_hour():02d}:00–{self._flat_hour():02d}:00 PKT, force-flat after"
                        if not (self._start_hour() <= 0 and self._flat_hour() >= 24) else "all hours"),
            "LEGS": "single position (1 leg)",
            "LOT": self.lot_for(1),
            "SAFETY": "breakeven all-hours; 8-2pm PKT window lifts it to PF~1.3 (demo only)",
        }
