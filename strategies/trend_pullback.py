"""
Strategy — "Trend Pullback (EMA cross + 20-EMA pullback)"

A single-entry, defined-risk, POSITIVE-SKEW trend-pullback (the '3-switch' setup).
This is NOT a basket scalper — one trade at a time, a fixed stop, a fixed 1:2 (or
1:3) target, and NO re-entry until the next cross. It is the opposite shape to the
scalpers and the first idea that survived walk-forward on EURUSD (3-min, ADX>=25,
15-pip stop, 1:2 = PF 1.16, positive in all 4 quarters). Thin edge, EURUSD-specific;
gold showed none. DEMO / out-of-sample testing only.

THE THREE SWITCHES (all must be on for a trade):
  1. ARM    — EMA_fast(20) crosses EMA_slow(50): cross up = longs only, cross down =
              shorts only. The opposite cross cancels everything and re-arms the
              other way.
  2. TRIGGER— within WINDOW (30) candles of the cross, when FLAT, a candle TOUCHES
              the fast EMA (long: bar.low <= EMA20 ; short: bar.high >= EMA20). Entry
              is that candle's CLOSE. One trade per cross. Optional ADX>=min gate and
              session-hours gate on the entry.
  3. LOCK   — stop = STOP_PIPS from entry; target = stop * RR (1:2 default). Placed at
              entry, never moved. No breakeven, no trailing.

RESETS: new (opposite) cross -> re-arm; WINDOW candles with no touch -> no trade this
cross; in a trade -> ignore new touches; trade closed (stop or target) -> wait for the
next cross.

PIPS are symbol-scaled by TPB_PIP (EURUSD 0.0001 -> 15 pips = 0.0015; gold 0.10).
Set SYMBOL=EURUSD + TPB_PIP=0.0001 for the validated edge. Fixed config.LOT (0.01).
"""
from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class TrendPullback(GridBasketScalp):
    key = "trend_pullback"
    name = "Trend Pullback (EMA cross + pullback)"
    description = ("Single-entry trend-pullback (positive skew): EMA20/50 cross arms the "
                  "direction, a pullback TOUCH of the EMA20 within 30 candles enters on the "
                  "close, fixed stop + 1:2 target, ONE trade per cross (no re-entry until the "
                  "next cross). Optional ADX and session-hours gates. The validated EURUSD "
                  "candidate (3-min, ADX>=25, 15-pip stop). DEMO / out-of-sample only.")

    # single entry, no grid, no burst, no cool-off
    max_trades       = 1
    burst_open       = 0
    manages_own_grid = True
    new_basket_delay = 0.0
    hedge            = False
    adx_min          = 0      # DISABLE the shared engine ADX entry filter — this strategy does
                              # its OWN ADX gate (TPB_USE_ADX / TPB_ADX_MIN) on its own timeframe
    adx_period       = 14

    def __init__(self, config):
        super().__init__(config)
        self._last_bt = None          # time of the last processed completed bar
        self._armed   = None          # "BUY" / "SELL" / None (switch 1)
        self._age     = 0             # bars since the cross
        self._traded  = False         # already took this cross's one trade

    # ─── knobs ───
    def _tf(self):        return str(getattr(self.config, "TPB_TF", "M3") or "M3")
    def _ema_f(self):     return max(2, int(getattr(self.config, "TPB_EMA_FAST", 20) or 20))
    def _ema_s(self):     return max(3, int(getattr(self.config, "TPB_EMA_SLOW", 50) or 50))
    def _window(self):    return max(1, int(getattr(self.config, "TPB_WINDOW", 30) or 30))
    def _pip(self):       return float(getattr(self.config, "TPB_PIP", 0.0001) or 0.0001)
    def _stop_price(self):return float(getattr(self.config, "TPB_STOP_PIPS", 15.0) or 15.0) * self._pip()
    def _rr(self):        return float(getattr(self.config, "TPB_RR", 2.0) or 2.0)
    def _tp_price(self):  return self._stop_price() * self._rr()
    def _use_adx(self):   return bool(getattr(self.config, "TPB_USE_ADX", True))
    def _adx_min(self):   return float(getattr(self.config, "TPB_ADX_MIN", 25.0) or 25.0)
    def _hours(self):
        lo = int(getattr(self.config, "TPB_HOUR_LO", 0) or 0)
        hi = int(getattr(self.config, "TPB_HOUR_HI", 24) or 24)
        return lo, hi

    @staticmethod
    def _ema_series(vals, p):
        if len(vals) < p:
            return [None] * len(vals)
        out = [None] * len(vals); s = sum(vals[:p]) / p; out[p - 1] = s; a = 2.0 / (p + 1)
        for i in range(p, len(vals)):
            s = vals[i] * a + s * (1 - a); out[i] = s
        return out

    def signal(self, ctx):
        """Dashboard 'trend' display: the armed direction while the window is live."""
        if self._armed and not self._traded and self._age <= self._window():
            return self._armed
        return None

    def evaluate(self, ctx):
        tf = self._tf()
        self.adx_tf = tf                      # _adx_value reads self.adx_tf

        # ── manage an OPEN position: fixed stop / target by PRICE (never moved) ──
        if ctx.count:
            pos = ctx.positions[0]
            entry = getattr(pos, "price_open", None)
            d = ctx.direction
            if entry is not None:
                sp = self._stop_price(); tp = self._tp_price()
                if d == "BUY":
                    if ctx.bid <= entry - sp:  return Decision.close("stop")
                    if ctx.bid >= entry + tp:  return Decision.close("target 1:%.1f" % self._rr())
                else:
                    if ctx.ask >= entry + sp:  return Decision.close("stop")
                    if ctx.ask <= entry - tp:  return Decision.close("target 1:%.1f" % self._rr())
            return Decision.hold(f"holding {d} {ctx.pnl:+.2f}")

        # ── FLAT: advance the bar state machine, maybe open ──
        need = self._ema_s() + self._window() + 10
        bars = ctx.bars_at(tf, max(need, 80))
        if not bars or len(bars) < self._ema_s() + 2:
            return Decision.hold("warming up")

        bt = bars[-1]["time"]
        want = None
        if bt != self._last_bt:               # a new bar just closed -> process it once
            self._last_bt = bt
            closes = [b["close"] for b in bars]
            ef = self._ema_series(closes, self._ema_f())
            es = self._ema_series(closes, self._ema_s())
            if None not in (ef[-1], ef[-2], es[-1], es[-2]):
                up = ef[-2] <= es[-2] and ef[-1] > es[-1]
                dn = ef[-2] >= es[-2] and ef[-1] < es[-1]
                if up or dn:                                  # switch 1: a cross
                    self._armed = "BUY" if up else "SELL"
                    self._age = 0; self._traded = False
                elif self._armed is not None:
                    self._age += 1
                # switch 2: pullback touch of the fast EMA within the window
                if self._armed and not self._traded and 1 <= self._age <= self._window():
                    e20 = ef[-1]
                    touch = (bars[-1]["low"] <= e20) if self._armed == "BUY" else (bars[-1]["high"] >= e20)
                    if touch and self._use_adx():
                        adx = self._adx_value(ctx)
                        if adx is None or adx < self._adx_min():
                            touch = False
                    if touch:
                        lo, hi = self._hours(); h = (bt // 3600) % 24
                        if not (lo <= h < hi):
                            touch = False
                    if touch:
                        want = self._armed

        if want is not None:
            self._traded = True               # switch 2: one trade per cross
            return Decision.open(want)         # engine lots at config.LOT

        if self._armed:
            return Decision.hold(f"armed {self._armed} age {self._age}/{self._window()}"
                                 + (" (traded — wait next cross)" if self._traded else ""))
        return Decision.hold("waiting for EMA cross")

    def params(self):
        return {
            "LOT": getattr(self.config, "LOT", 0.01),
            "timeframe": self._tf(),
            "ema": f"{self._ema_f()}/{self._ema_s()}",
            "stop": f"{getattr(self.config,'TPB_STOP_PIPS',15.0):.0f}p ({self._stop_price():.5f})",
            "target": f"1:{self._rr():.1f}",
            "adx": f">={self._adx_min():.0f}" if self._use_adx() else "off",
            "hours": "all" if self._hours() == (0, 24) else "%d-%d UTC" % self._hours(),
        }
