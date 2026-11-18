"""
Strategy — "DI Live Cross (DMI)"

The CHART-FAITHFUL sibling of "DI Trend Scalp (DMI)". The side is simply WHICH DI
line is on top, read on the LIVE (still-forming) bar — exactly what the eye sees on
the BeikabuOyaji DMI the user charts, with no lag and no smoothing:

  gap = DI+ (green) - DI- (red), computed on the FORMING bar (repaints each tick):
    gap > 0  (green above red)  -> BUY
    gap < 0  (red above green)   -> SELL

FLIP + REVERSE (the point of this strategy):
  The instant the lines CROSS (gap changes sign), an open basket is CLOSED (reason
  'flip') and — because new_basket_delay = 0 — a new basket opens on the OTHER side
  the next cycle. So it closes and immediately starts scalping the flipped direction.
  The flip is NEVER gated by ADX, so a cross ALWAYS closes the basket — there is no
  "ADX dropped below the gate, so it just held the losing basket" blind spot (the
  hole that bit DI Trend Scalp on the live −$80 basket).

TWO differences from DI Trend Scalp that make it match the chart:
  1. LIVE forming bar, not completed bars  -> kills the up-to-one-bar (≈5-min) lag.
  2. Raw line CROSS (gap sign), not a 3-bar gap slope -> flips exactly at the cross.

TURN FLIP (DISCROSS_TURN_FLIP, default ON) — the earlier, more responsive trigger:
  The side is (which DI line is on TOP) × (is that LEADING line rising or falling),
  measured over DISCROSS_TURN_BARS bars:
      red on top & rising   -> SELL        green on top & rising -> BUY
      red on top & FALLING  -> flip to BUY  green on top & FALLING -> flip to SELL
  So when the leading line PEAKS and rolls over, it flips the basket IMMEDIATELY —
  even before the lines cross (red can still be above green). This catches the top/
  bottom of the move, not the late crossover. Turn it OFF for pure cross-only flips
  (side = whichever line is simply on top).

OPTIONAL ADX FILTER (default OFF): with DISCROSS_USE_ADX on, a NEW basket only opens
while ADX(DISCROSS_DI_PERIOD) > DISCROSS_ADX_MIN (keeps it out of dead chop). It
gates OPENS only — never the flip-close.

HONEST CAVEAT — this is damage control, not an edge:
  The live bar REPAINTS. In real time the lines can cross and un-cross WITHIN one
  forming bar, so this WILL whipsaw — every flip closes + reopens and pays spread.
  The chart only looks clean in hindsight (you see finished candles). It is a
  negative-skew basket scalp (backtest PF ~0.8); matching the chart does not make it
  profitable. No hard stop is baked in (basket_stop effectively off), so the engine's
  LIVE basket-stop setting is in full control — set a $ stop there to bound a
  whipsaw day. Backtest note: the sim has no forming bar, so _live_side falls back to
  COMPLETED bars — the backtest exercises the cross logic but CANNOT reproduce the
  intrabar repaint (that needs tick replay). Demo first.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class DiCrossScalp(GridBasketScalp):
    key = "di_cross_scalp"
    name = "DI Live Cross (DMI)"
    adx_min = 0                      # shared ADX entry filter OFF; we run our OWN optional one
    basket_stop = -1e9              # NO baked-in hard stop (engine's live stop controls it)
    new_basket_delay = 0.0           # reverse immediately after a flip-close
    confirm_checks = 1               # open the new side without a long wait
    description = ("Chart-faithful DI scalper on the LIVE forming bar: side = which "
                   "DMI line is on top AND which way that leading line is turning. It "
                   "flips + reverses on a line CROSS and (default on) the moment the "
                   "leading line PEAKS/rolls over — before any cross. Optional ADX "
                   "filter (default off). Repaints -> whipsaws; demo only.")

    # ---- config-driven knobs (dashboard-editable, read live) ----
    def _tf(self):         return str(getattr(self.config, "DISCROSS_TF", "M5") or "M5").strip().upper()
    def _di_period(self):  return max(2, int(getattr(self.config, "DISCROSS_DI_PERIOD", 14) or 14))
    def _use_adx(self):    return bool(getattr(self.config, "DISCROSS_USE_ADX", False))
    def _adx_min(self):    return float(getattr(self.config, "DISCROSS_ADX_MIN", 20.0) or 0.0)
    def _turn_flip(self):  return bool(getattr(self.config, "DISCROSS_TURN_FLIP", True))
    def _turn_bars(self):  return max(1, int(getattr(self.config, "DISCROSS_TURN_BARS", 2) or 2))
    def _converge(self):   return bool(getattr(self.config, "DISCROSS_CONFIRM_CONVERGE", False))
    def _caution_trim(self):return bool(getattr(self.config, "DISCROSS_CAUTION_TRIM", False))
    def _caution_legs(self):return max(1, int(getattr(self.config, "DISCROSS_CAUTION_LEGS", 2) or 2))
    def _flip_cooldown(self):return max(0, int(getattr(self.config, "DISCROSS_FLIP_COOLDOWN", 0) or 0))
    def _flat_on_turn(self):return bool(getattr(self.config, "DISCROSS_FLAT_ON_TURN", False))
    def _reopen_cooldown(self):return max(0, int(getattr(self.config, "DISCROSS_REOPEN_COOLDOWN", 0) or 0))
    def _max_per_run(self): return 0    # baskets per rising run; 0 = unlimited (subclass may override)

    def __init__(self, config):
        super().__init__(config)
        self._flip_side = None      # opposite side currently waiting out the cooldown
        self._flip_since = None     # tick time (s) that opposite signal first appeared
        self._prev_count = 0        # basket size last cycle (to detect open/close transitions)
        self._last_close = None     # tick time (s) the last basket closed (reopen cooldown)
        self._run_opens = 0         # baskets opened in the current rising run (per-run cap)

    def _need(self):
        """Bars to fetch for a settled Wilder DI read (same window as base._dmi),
        plus the turn-slope lookback so we can also read the line a few bars back."""
        return max(self._di_period() * 6, 60) + self._turn_bars() + 2

    def _live_side(self, ctx):
        """The side the chart implies RIGHT NOW, read on the LIVE forming bar (falls
        back to COMPLETED bars when there's no forming bar, e.g. backtest). Returns
        (side, data_ok): side is "BUY"/"SELL"/None; data_ok is False ONLY while warming
        up (so a caller can tell a deliberate flat from 'no data yet').

        FLAT mode (DISCROSS_FLAT_ON_TURN) -> momentum gate: trade the DOMINANT line only
        while it is RISING; when it stops rising, side = None (go flat, no flip).
        TURN_FLIP off -> pure cross: BUY if DI+ is on top, SELL if DI- is on top.
        TURN_FLIP on  -> (which line is on top) × (leading line rising/falling): red on
        top & falling -> flip BUY, green on top & falling -> flip SELL."""
        bars = ctx.live_bars_at(self._tf(), self._need())
        if not bars:
            bars = ctx.bars_at(self._tf(), self._need())     # backtest / no live bar
        dip, dim, gap = self._dmi_gap_from_bars(bars, self._di_period())
        if gap is None:
            return None, False                               # warming up / no data
        cross_side = "BUY" if gap > 0 else ("SELL" if gap < 0 else None)
        if not self._turn_flip() and not self._flat_on_turn():
            return cross_side, True                          # pure cross
        k = self._turn_bars()
        past = self._dmi_gap_from_bars(bars[:-k] if k < len(bars) else None,
                                       self._di_period())
        pdip, pdim, _pg = past
        if pdip is None:
            return cross_side, True                          # not enough history -> cross only
        green_slope = dip - pdip                             # DI+ (green) own slope
        red_slope = dim - pdim                               # DI- (red) own slope
        # FLAT (momentum-gate) mode: only trade the DOMINANT line while it RISES, else
        # None -> the basket is closed to FLAT and no new one opens until a line rises.
        if self._flat_on_turn():
            if dip >= dim:                                   # green dominant -> BUY only while green rises
                return ("BUY" if green_slope > 0 else None), True
            else:                                            # red dominant -> SELL only while red rises
                return ("SELL" if red_slope > 0 else None), True
        converge = self._converge()
        if dip >= dim:                                       # GREEN (DI+) on top -> a BUY regime
            if green_slope >= 0:
                return "BUY", True                           # leader still rising -> hold BUY
            # green (leader) falling -> flip to SELL. With convergence on, only flip if
            # the RED line is also turning UP toward green (a real pinch), else hold.
            if converge and red_slope <= 0:
                return "BUY", True                           # bottom line not converging -> no flip
            return "SELL", True
        else:                                                # RED (DI-) on top -> a SELL regime
            if red_slope >= 0:
                return "SELL", True                          # leader still rising -> hold SELL
            # red (leader) falling -> flip to BUY. With convergence on, only flip if the
            # GREEN line is also turning UP toward red, else hold the SELL.
            if converge and green_slope <= 0:
                return "SELL", True                          # bottom line not converging -> no flip
            return "BUY", True

    def _caution(self, ctx):
        """TRUE while the basket is in the user's 'unconfirmed turn' danger zone: the
        LEADING (on-top) DI line has rolled over AGAINST the open basket, but the OTHER
        line is NOT yet converging toward it (they're still running the same way). This
        is the exact state converge HOLDS on (no flip) — a reversal may be building but
        isn't confirmed. We use it to CAP the basket size (stop stacking legs), not to
        flip. False when flat, warming up, or the leader is still with the basket."""
        if not ctx.count:
            return False
        bars = ctx.live_bars_at(self._tf(), self._need())
        if not bars:
            bars = ctx.bars_at(self._tf(), self._need())
        dip, dim, gap = self._dmi_gap_from_bars(bars, self._di_period())
        if gap is None:
            return False
        k = self._turn_bars()
        pdip, pdim, _pg = self._dmi_gap_from_bars(bars[:-k] if k < len(bars) else None,
                                                  self._di_period())
        if pdip is None:
            return False
        green_slope = dip - pdip
        red_slope = dim - pdim
        d = ctx.direction
        if dip >= dim:                                       # GREEN on top -> BUY leads
            # leader (green) rolling over AND red not converging up toward it
            return d == "BUY" and green_slope < 0 and red_slope <= 0
        else:                                                # RED on top -> SELL leads
            # leader (red) rolling over AND green not converging up toward it
            return d == "SELL" and red_slope < 0 and green_slope <= 0

    def signal(self, ctx):
        """Side for a NEW basket = which line is on top now (FLAT mode: only while that
        line is RISING). The optional ADX filter (default off) blocks OPENS in chop."""
        side, _ok = self._live_side(ctx)
        if side is None:
            return None
        if self._use_adx():
            adx = self._dmi_adx(ctx, self._tf(), self._di_period())
            if adx is None or adx < self._adx_min():
                return None
        return side

    def evaluate(self, ctx):
        # Track basket closes for the reopen cooldown: a basket that was open last cycle
        # and is flat now just closed -> start the timer (covers target/flip/flat/stop).
        now = getattr(getattr(ctx, "tick", None), "time", None)
        if self._prev_count and ctx.count == 0:
            self._last_close = now
        if self._prev_count == 0 and ctx.count > 0:
            self._run_opens += 1              # a new basket just opened in this rising run
        self._prev_count = ctx.count

        # Exit an open basket against the live DI read. FLAT mode: go flat the moment the
        # dominant line stops rising (no flip). FLIP mode: flip+reverse on a cross / turn
        # (optional cooldown). Never ADX-gated, so an exit always fires.
        flip_pending = False
        if ctx.count:
            side, ok = self._live_side(ctx)
            if self._flat_on_turn():
                # MOMENTUM GATE: close to FLAT when the dominant line stops rising (side
                # None) or the other line took over (side != direction). Ignore a warmup
                # None (ok False) so we don't close on missing data.
                if ok and side != ctx.direction:
                    self._flip_side = self._flip_since = None
                    return Decision.close("flat" if side is None else "flip")
            else:
                cd = self._flip_cooldown()
                if side is not None and side != ctx.direction:
                    if cd <= 0:
                        self._flip_side = self._flip_since = None
                        return Decision.close("flip")        # no cooldown: flip at once
                    # COOLDOWN: the opposite signal must hold CONTINUOUSLY for cd seconds.
                    if self._flip_side != side or self._flip_since is None:
                        self._flip_side = side; self._flip_since = now   # start the timer
                    elif now is not None and now - self._flip_since >= cd:
                        self._flip_side = self._flip_since = None
                        return Decision.close("flip")        # held long enough -> flip
                    flip_pending = True                      # opposite present, not aged yet
                elif side == ctx.direction:
                    self._flip_side = self._flip_since = None  # signal re-agrees -> cancel

        # Leg cap for this cycle. A PENDING flip freezes the basket (no new legs; the
        # target/stop in super() still exit). Otherwise the caution trim applies: leader
        # turned against the basket but the other line hasn't converged -> cap stacking.
        if ctx.count and flip_pending:
            self.max_trades = ctx.count
        elif ctx.count and self._caution_trim() and self._caution(ctx):
            self.max_trades = min(type(self).max_trades, self._caution_legs())
        else:
            self.max_trades = type(self).max_trades

        # PER-RUN CAP: at most _max_per_run() baskets per RISING run. While flat, if the
        # dominant line has stopped rising (side None) the run is over -> reset the count;
        # if it's still rising but we've already taken our baskets this run, stay flat
        # until it turns. Caps re-entry into the SAME momentum leg (the main churn source).
        mpr = self._max_per_run()
        if mpr > 0 and ctx.count == 0:
            side, ok = self._live_side(ctx)
            if ok and side is None:
                self._run_opens = 0                         # momentum flat -> new run next rise
            elif side is not None and self._run_opens >= mpr:
                return Decision.hold("per-run cap reached")

        # REOPEN COOLDOWN: when flat, don't open a NEW basket until it has been at least
        # DISCROSS_REOPEN_COOLDOWN seconds since the last basket closed. Blocks the
        # open->target->instant-reopen churn; never blocks an exit (count>0 path above).
        rc = self._reopen_cooldown()
        if (ctx.count == 0 and rc > 0 and self._last_close is not None
                and now is not None and now - self._last_close < rc):
            return Decision.hold("reopen cooldown")
        return super().evaluate(ctx)

    def params(self):
        p = super().params()
        p["TREND"] = f"DMI DI — LIVE bar ({self._tf()}, p{self._di_period()})"
        reopen = (f"wait {self._reopen_cooldown()}s after a close"
                  if self._reopen_cooldown() > 0 else "off (reopen at once)")
        if self._flat_on_turn():
            p["MODE"] = (f"FLAT on turn — trade only while the dominant line RISES "
                         f"(sensitivity {self._turn_bars()} candles)")
            p["ON_TURN"] = "close to flat (no flip); wait for a line to rise again"
            if self._max_per_run() > 0:
                p["PER_RUN"] = f"max {self._max_per_run()} basket(s) per rising run"
            p["REOPEN_COOLDOWN"] = reopen
            p["ADX_GATE"] = (f">{self._adx_min():.0f} (opens only)" if self._use_adx() else "off")
            return p
        p["FLIP_ON"] = (f"cross + leading-line turn (sensitivity {self._turn_bars()} candles)"
                        if self._turn_flip() else "cross only (which line on top)")
        if self._turn_flip() and self._converge():
            p["TURN_CONFIRM"] = "both lines converging"
        p["CAUTION_TRIM"] = (f"cap {self._caution_legs()} legs on unconfirmed turn"
                             if self._caution_trim() else "off")
        p["FLIP_COOLDOWN"] = (f"signal must hold {self._flip_cooldown()}s"
                              if self._flip_cooldown() > 0 else "off (flip instantly)")
        p["REOPEN_COOLDOWN"] = reopen
        p["ADX_GATE"] = (f">{self._adx_min():.0f} (opens only)" if self._use_adx() else "off")
        p["ON_FLIP"] = "close + reverse"
        return p
