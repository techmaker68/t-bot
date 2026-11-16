"""
Strategy — "MA200 Retest (trend)"

A positive-skew TREND-CONTINUATION trade — the validated sibling of Trend Rider,
with a pullback entry. Built from the social-clip MA200 + DMI idea and confirmed on
a cost-aware walk-forward (XAUUSD M15, ~2.1yr Oct2024->Nov2026: PF 1.24, net
+$1868/0.01-lot, 4/4 quarters positive, worst trade -$70). Single position, small
capped stop, winner LET RUN to the trend flip — NO fixed take-profit.

THE EDGE IS THE EXIT, NOT THE ENTRY CANDLE. Tested exhaustively this session:
  - A trailing stop HURTS it (chops the fat-tail winners) -> keep the ride-to-flip.
  - Requiring a "strong"/high-volume candle HURTS it (you buy the top of the bounce;
    gold has no real volume anyway) -> a plain confirmation candle is enough.
  - Capping the initial stop at ~1.5xATR IMPROVES everything (PF 1.18->1.24, worst
    -$172->-$70) because winners never touch their stop, so the cap only shrinks
    losers. 1.5xATR is the floor; tighter clips winners and breaks the walk-forward.

HOW IT TRADES  (all signals on COMPLETED `MA200R_TF` bars, default M15)
  REGIME : price vs SMA(MA200R_MA_PERIOD). Above -> longs only; below -> shorts only.
  RETEST : the last MA200R_RETEST_LOOK bars pulled back to within
           MA200R_RETEST_ATR x ATR of the MA (a pullback, not an extension).
  CONFIRM: the latest bar closes back on the trend side of the MA and is the trend
           colour (green for a long, red for a short).
  CONVICTION (MA200R_DI_GAP): the DMI DI lines agree with the trend AND the gap is
           WIDENING (DI+ > DI- and gap bigger than the prior bar, for a long). This
           is the filter that saved the weakest walk-forward quarter.
  ENTRY  : one 0.01 lot, once per completed bar.
  STOP   : max(pullback swing low, entry - MA200R_STOP_ATR x ATR)  [mirror for short]
           -- a price level, stored for the life of the trade.
  EXIT   : ride until a bar CLOSES back across the MA (trend flip), or the stop is
           hit. NO fixed profit target (the uncapped ride is the whole edge).

CAPITAL NOTE: the honest max drawdown is ~$663 at 0.01 lot (long losing streaks at a
~15% win rate), so this needs a ~$2k+ account to run the minimum lot safely -- it is
NOT a small-account strategy. Demo only; fixed 0.01 lot.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class MA200Retest(GridBasketScalp):
    key = "ma200_retest"
    name = "MA200 Retest (trend)"
    adx_min = 0                      # its own positive-skew edge; no shared ADX gate
    description = ("Trend-continuation pullback: price retests the MA200 in the trend "
                   "direction, confirmed by a candle + DMI DI-gap conviction. ONE "
                   "position, 1.5xATR-capped stop, ride to the MA flip (no profit "
                   "cap) — positive skew, PF~1.24 on a 2yr cost-aware walk-forward. "
                   "Needs ~$2k+ to size safely. Demo only.")

    # single entry, no grid/basket machinery
    max_trades = 1
    burst_open = 0
    base_lot = None                  # None -> config.LOT (0.01)
    new_basket_delay = 0.0
    # enter only on a fresh completed bar (matches the backtest; exits run every tick)
    entries_on_new_bar_only = True
    entry_bar_tf = "M15"

    def __init__(self, config):
        super().__init__(config)
        self._stop = None            # stored stop PRICE for the open trade
        self._last_entry_bar_t = None

    # ---- config-driven knobs (dashboard-editable, read live) ----
    def _tf(self):          return str(getattr(self.config, "MA200R_TF", "M15") or "M15").strip().upper()
    def _ma_period(self):   return max(5, int(getattr(self.config, "MA200R_MA_PERIOD", 200) or 200))
    def _look(self):        return max(1, int(getattr(self.config, "MA200R_RETEST_LOOK", 5) or 5))
    def _retest_atr(self):  return float(getattr(self.config, "MA200R_RETEST_ATR", 0.5) or 0.5)
    def _stop_atr(self):    return float(getattr(self.config, "MA200R_STOP_ATR", 1.5) or 1.5)
    def _atr_period(self):  return max(2, int(getattr(self.config, "MA200R_ATR_PERIOD", 14) or 14))
    def _di_period(self):   return max(2, int(getattr(self.config, "MA200R_DI_PERIOD", 14) or 14))
    def _use_gap(self):     return bool(getattr(self.config, "MA200R_DI_GAP", True))

    def _frame(self, ctx):
        """Pull the completed-bar frame + derived values, or None if warming up."""
        tf = self._tf()
        bars = ctx.bars_at(tf, self._ma_period() + 60)
        if not bars or len(bars) < self._ma_period() + 2:
            return None
        closes = [b["close"] for b in bars]
        ma = sum(closes[-self._ma_period():]) / self._ma_period()
        atr = self._atr_from_bars(bars, self._atr_period())
        if atr is None or atr <= 0:
            return None
        return bars, closes, ma, atr

    def signal(self, ctx):
        """Dashboard trend display: regime side, confirmed by the DI lines."""
        fr = self._frame(ctx)
        if fr is None:
            return None
        _, closes, ma, _ = fr
        last = closes[-1]
        dip, dim, _, _ = self._dmi(ctx, self._tf(), self._di_period())
        if dip is None:
            return "BUY" if last > ma else "SELL"
        if last > ma and dip >= dim:
            return "BUY"
        if last < ma and dim >= dip:
            return "SELL"
        return None

    def evaluate(self, ctx):
        fr = self._frame(ctx)
        if fr is None:
            return Decision.hold("warming up")
        bars, closes, ma, atr = fr

        # ---- manage an open position: stop (price) or MA-flip exit (ride) ----
        if ctx.count:
            direction = ctx.direction
            stop = self._stop
            if stop is None:                       # reconstruct after a restart
                po = ctx.positions[0].price_open
                stop = (po - self._stop_atr() * atr) if direction == "BUY" \
                    else (po + self._stop_atr() * atr)
            last_close = closes[-1]
            if direction == "BUY":
                if ctx.mid <= stop:
                    self._stop = None
                    return Decision.close("stop")
                if last_close < ma:
                    self._stop = None
                    return Decision.close("flip")
            else:
                if ctx.mid >= stop:
                    self._stop = None
                    return Decision.close("stop")
                if last_close > ma:
                    self._stop = None
                    return Decision.close("flip")
            return Decision.hold(f"riding {direction} stop {stop:.2f} / MA {ma:.2f}")

        # ---- flat: look for a pullback-retest entry (once per completed bar) ----
        self._stop = None
        cur_bar_t = int(bars[-1]["time"])
        last_c = closes[-1]
        last_o = bars[-1]["open"]
        up = last_c > ma
        look = self._look()
        lows = [b["low"] for b in bars[-look:]]
        highs = [b["high"] for b in bars[-look:]]
        dip, dim, gap, gap_prev = self._dmi(ctx, self._tf(), self._di_period())
        use_gap = self._use_gap()

        if up:
            near = min(lows) <= ma + self._retest_atr() * atr
            conf = (last_c > last_o) and (last_c > ma)
            gapok = (not use_gap) or (dip is not None and gap > 0 and gap > gap_prev)
            if near and conf and gapok and cur_bar_t != self._last_entry_bar_t:
                stop = max(min(lows), last_c - self._stop_atr() * atr)
                if (last_c - stop) >= 0.2 * atr:
                    self._stop = stop
                    self._last_entry_bar_t = cur_bar_t
                    return Decision.open("BUY", self.lot_for(1))
        else:
            near = max(highs) >= ma - self._retest_atr() * atr
            conf = (last_c < last_o) and (last_c < ma)
            gapok = (not use_gap) or (dip is not None and gap < 0 and gap < gap_prev)
            if near and conf and gapok and cur_bar_t != self._last_entry_bar_t:
                stop = min(max(highs), last_c + self._stop_atr() * atr)
                if (stop - last_c) >= 0.2 * atr:
                    self._stop = stop
                    self._last_entry_bar_t = cur_bar_t
                    return Decision.open("SELL", self.lot_for(1))

        side = "long" if up else "short"
        return Decision.hold(f"{side}: waiting for a {self._tf()} MA{self._ma_period()} retest")

    def params(self):
        p = super().params()
        p["LOT"] = self._p("base_lot", "LOT")
        p["MAX_TRADES"] = 1
        p["TF"] = self._tf()
        p["MA"] = f"SMA{self._ma_period()}"
        p["STOP"] = f"{self._stop_atr():.2g}xATR cap @ pullback"
        p["EXIT"] = "MA flip (ride, no TP)"
        p["DI_GAP"] = "on" if self._use_gap() else "off"
        return p
