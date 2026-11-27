"""DI + Breakout Scalper (brkscalp) — user's idea.

Trades the DMI DI lines (read on the LIVE forming bar for near-real-time turns) confirmed by the
Breakout-Probability meter, and scalps many INDEPENDENT 0.01 legs that each bank at a small net
profit and immediately reopen in the current signal direction.

ENTRY (direction `want`), on config.TIMEFRAME (switch M1/M5 with the global Timeframe):
  top line = whichever DI line is higher (green=DI+, red=DI-).
  - CONTINUATION: top=green rising AND up% >= MIN  -> BUY ;  top=red rising AND dn% >= MIN -> SELL
  - REVERSAL   : top turns DOWN (or the lines CONVERGE) -> trade the BOTTOM line, if the matching
                 probability >= MIN  (green-top turns down + dn%>=MIN -> SELL ; red-top turns down
                 + up%>=MIN -> BUY).
  The probability meter gate (default >= 60) must be met on the side matching the trade.

EXIT:
  - Each leg banks INDEPENDENTLY at +TP net (default $0.50; MT5 profit is net of spread).
  - Loss handling is a knob (BRKSCALP_LOSS_MODE):
      "off"  = no stop (a losing leg rides until it reaches +TP — the capped-win trap, by request),
      "stop" = per-leg hard $ stop (BRKSCALP_STOP, negative),
      "flip" = close ALL legs when the signal flips against the basket, then reverse.
  - After any leg closes, a new leg opens next cycle in the current direction (up to N legs).

N = the global "Basket legs" knob (BASKET_BURST); 0 -> default 5. DEMO/analysis — capped-win scalpers
are a proven negative-skew trap on gold; validate by the faithful 1-sec backtest before trusting.
"""
from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class BrkScalp(GridBasketScalp):
    key = "brkscalp"
    name = "DI + Breakout Scalper"
    max_trades = 20                     # hard cap; the live N comes from BASKET_BURST (see _n)
    hedge = False
    manages_own_grid = True             # engine: exempt from the BASKET_BURST universal open-burst + add-cap
    burst_open = 0                      # OVERRIDE parent's 6 — NO burst; legs fill ONE PER TICK (see evaluate)
    new_basket_delay = 0.0              # OVERRIDE parent's 6.0 — NO cool-off; reopen immediately when flat
    description = ("Scalps the DMI DI lines (live-bar, near real-time) confirmed by the Breakout-"
                  "Probability meter. Trades WITH the rising top line, or FADES toward the bottom "
                  "line when the top turns down / the lines converge — only when the matching "
                  "probability >= the minimum. Many independent 0.01 legs, each banks at +$0.50 net "
                  "and reopens. Loss handling is a knob (none / per-leg stop / close-on-flip). "
                  "DEMO: capped-win scalpers are a proven negative-skew trap on gold — analyse first.")

    def __init__(self, config):
        super().__init__(config)
        self._wait_reason = None

    # ─── knobs ───
    def _tf(self):        return getattr(self.config, "TIMEFRAME", "M5")
    def _tp(self):        return float(getattr(self.config, "BRKSCALP_TP", 0.5) or 0.5)
    def _loss_mode(self): return str(getattr(self.config, "BRKSCALP_LOSS_MODE", "flip") or "flip").lower()
    def _stop(self):      return float(getattr(self.config, "BRKSCALP_STOP", -1.0) or -1.0)
    def _di_period(self): return max(2, int(getattr(self.config, "BRKSCALP_DI_PERIOD", 14) or 14))
    def _slope_bars(self):return max(1, int(getattr(self.config, "BRKSCALP_SLOPE_BARS", 2) or 2))
    def _conv_gap(self):  return abs(float(getattr(self.config, "BRKSCALP_CONVERGE_GAP", 8.0) or 8.0))
    def _prob_min(self):  return float(getattr(self.config, "BRKSCALP_PROB_MIN", 60.0) or 60.0)
    def _prob_perc(self): return float(getattr(self.config, "BRKSCALP_PROB_PERC", 1.0) or 1.0)
    def _bidir(self):     return bool(getattr(self.config, "BRKSCALP_BIDIR", False))
    def _lookback(self):  return int(getattr(self.config, "BRKPROB_LOOKBACK", 2000) or 2000)
    def _n(self):
        n = int(getattr(self.config, "BASKET_BURST", 0) or 0)
        return min(self.max_trades, n if n > 0 else 5)

    # ─── DI state on the LIVE forming bar (near real-time, no bar-close lag) ───
    def _di_state(self, ctx):
        tf = self._tf(); p = self._di_period(); sl = self._slope_bars()
        need = p * 6 + sl + 4
        comp = ctx.bars_at(tf, need)
        if not comp or len(comp) < p * 2 + 2 + sl:
            return None
        live = list(comp)
        lf = getattr(ctx, "live_bars_at", None)
        if lf is not None:
            try:
                lb = lf(tf, 1)
                fb = lb[-1] if lb else None
                if fb and fb.get("time") and fb["time"] > comp[-1]["time"]:
                    live = comp + [fb]
            except Exception:
                pass
        dip, dim, gap = self._dmi_gap_from_bars(live, p)
        past = live[:-sl] if len(live) > sl else live
        dip_p, dim_p, gap_p = self._dmi_gap_from_bars(past, p)
        if dip is None or dip_p is None:
            return None
        top = "green" if dip >= dim else "red"
        top_now = dip if top == "green" else dim
        top_past = dip_p if top == "green" else dim_p
        rising = top_now > top_past
        converging = (abs(dip - dim) < self._conv_gap()) and (abs(gap) < abs(gap_p))
        return top, rising, converging, dip, dim

    def _prob(self, ctx):
        bp = self._breakout_prob(ctx, tf=self._tf(), perc=self._prob_perc(),
                                 levels=1, lookback=self._lookback())
        if not bp:
            return None
        return bp["up"][0], bp["dn"][0]

    def signal(self, ctx):
        """Current trade direction (for the dashboard + opens), or None. Sets _wait_reason."""
        self._wait_reason = None
        st = self._di_state(ctx)
        if st is None:
            self._wait_reason = "waiting — DI warming up"
            return None
        pr = self._prob(ctx)
        if pr is None:
            self._wait_reason = "waiting — probability warming up"
            return None
        top, rising, conv, dip, dim = st
        up, dn = pr; mn = self._prob_min()
        want = None
        if top == "green":
            if rising and up >= mn:
                want = "BUY"
            elif (not rising or conv) and dn >= mn:
                want = "SELL"
        else:  # red on top
            if rising and dn >= mn:
                want = "SELL"
            elif (not rising or conv) and up >= mn:
                want = "BUY"
        if want is None:
            self._wait_reason = (f"waiting — top {top} {'rising' if rising else 'turning'}, "
                                 f"prob up {up:.0f}/dn {dn:.0f} < {mn:.0f}")
        return want

    def evaluate(self, ctx):
        positions = ctx.positions
        tp = self._tp(); mode = self._loss_mode(); bidir = self._bidir()
        side = None
        if positions:
            side = "BUY" if getattr(positions[0], "type", 0) == 0 else "SELL"
        want = self.signal(ctx)

        # 1) Independent per-leg TAKE-PROFIT: bank every leg that reached +TP net (direction-agnostic).
        if positions:
            winners = [p for p in positions if p.profit >= tp]
            if winners:
                return Decision.close_many([p.ticket for p in winners], note=f"+${tp:.2f} leg TP")
            # 2) Loss handling. "flip" (close-all-on-reverse) is disabled under bidirectional fill,
            #    because there we WANT opposite legs instead of closing the basket.
            if mode == "stop":
                st = self._stop()
                losers = [p for p in positions if p.profit <= st]
                if losers:
                    return Decision.close_many([p.ticket for p in losers], note=f"leg stop ${st:.2f}")
            elif mode == "flip" and not bidir and want is not None and side is not None and want != side:
                return Decision.close_many([p.ticket for p in positions], note="signal flipped — close & reverse")

        # 3) ENTRY — ONE leg per tick, up to N. Each leg is decided fresh at THIS tick:
        #    bidir OFF -> only add in the basket's existing direction (flip = stop adding / hold).
        #    bidir ON  -> add in the LIVE direction even if it opposes the open legs (mixed basket).
        n = self._n()
        if not positions:
            if want is not None:
                return Decision.open(want)
            return Decision.hold(self._wait_reason or "waiting — no DI+prob setup")
        if want is not None and len(positions) < n and (bidir or want == side):
            return Decision.add(want)                      # one leg, in the direction live right now
        if want is not None and want != side and not bidir:
            # single-direction mode, signal flipped: don't hedge — hold until the legs clear
            return Decision.hold("signal flipped — holding legs to TP/stop (not reversing)")
        return Decision.hold(f"scalp running ({len(positions)}/{n})"
                             + (" ⇄ bidir" if bidir else ""))

    def params(self):
        return {
            "LOT": getattr(self.config, "LOT", 0.01),
            "timeframe": self._tf(), "legs": self._n(),
            "leg_tp": f"+${self._tp():.2f} net", "loss_mode": self._loss_mode(),
            "stop": f"${self._stop():.2f}" if self._loss_mode() == "stop" else "—",
            "prob_min": f"{self._prob_min():.0f}%", "di_period": self._di_period(),
        }
