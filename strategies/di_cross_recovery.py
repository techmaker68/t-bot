"""
Strategy — "DI Live Cross Recovery (DMI)"

The HEDGE-RECOVERY variant the user designed: instead of closing a basket when the
trend reverses, HOLD it and open a BIGGER opposite basket to recover, closing the whole
stack only when the combined P&L reaches the profit target. It reuses DI Live Cross FLAT's
signal (the dominant DMI line, read on the live forming bar) and does NOT add new config
knobs — the initial leg count is the usual basket-legs setting, the +$2 target is the
usual basket profit target, and the daily cap is the engine's DAILY_PROFIT_TARGET.

WHAT IT DOES (Option B — reopen on every target)
  1. Open an initial basket (`max_trades` legs, e.g. 2) when the dominant DI line is RISING.
  2. If the combined P&L hits the target (+$2) -> close the stack. Still flat and the line
     still rising -> OPEN AGAIN (no per-run cap; it banks the target repeatedly through an
     uptrend).
  3. If instead the trend REVERSES (the OPPOSITE line crosses on top AND starts rising) and
     that holds for `recovery_cooldown` seconds -> DON'T close. Open ONE bigger opposite
     basket (initial legs + `recovery_extra`, e.g. 3) and hold BOTH. No further adds.
  4. Close everything when the combined P&L of the two baskets reaches the target.

DANGER — READ THIS (not baked away)
  There is NO stop and NO time window here. If, after the recovery opens, price reverses
  AGAIN, the bigger opposite basket is now the loser and the combined stack can sit deeply
  underwater with nothing to cut it. Tick-replay measured floating drawdowns to −$287 run
  all-day (an infinite-margin artifact — a small real account is liquidated long before).
  The only thing that bounded it (−$74) was trading a MORNING window and FORCING FLAT
  before the afternoon/news — which this bot does NOT yet do. So: DEMO ONLY, and pair it
  with the engine's DAILY_PROFIT_TARGET / DAILY_LOSS_LIMIT. It is a bounded loser at best
  (PF ~1 on a kind month, negative over a fuller sample). 0.01 lot.
"""

from .di_cross_flat import DiCrossFlat
from .base import Decision


class DiCrossRecovery(DiCrossFlat):
    key = "di_cross_recovery"
    name = "DI Live Cross Recovery (DMI)"
    recovery_cooldown = 60     # sec the reversal (opposite line on top + rising) must hold first
    recovery_extra = 1         # recovery basket size = initial legs + this  (e.g. 2 -> 3)
    new_basket_delay = 0.0
    confirm_checks = 1
    burst_open = 1             # fill leg-by-leg, not a burst, so the hedge builds cleanly
    description = ("Hedge-recovery: on a confirmed reversal it does NOT close the stuck "
                   "basket — it opens a bigger opposite basket and closes the whole stack "
                   "at a combined +$ target. No stop, no time window -> can sit deeply "
                   "underwater. Demo only; use the daily target/loss caps.")

    def __init__(self, config):
        super().__init__(config)
        self._rec_done = False     # recovery basket already added for the current stack
        self._cd = None            # tick time the reversal first appeared (cooldown timer)
        self._stack_dir = None     # direction of the initial basket
        self._rec_dir = None       # direction of the recovery basket (opposite)

    # ---- DMI state (dip, dim, green-slope, red-slope) on the live forming bar ----
    def _state(self, ctx):
        bars = ctx.live_bars_at(self._tf(), self._need())
        if not bars:
            bars = ctx.bars_at(self._tf(), self._need())
        dip, dim, gap = self._dmi_gap_from_bars(bars, self._di_period())
        if gap is None:
            return None
        k = self._turn_bars()
        pdip, pdim, _pg = self._dmi_gap_from_bars(bars[:-k] if k < len(bars) else None,
                                                  self._di_period())
        if pdip is None:
            return None
        return dip, dim, dip - pdip, dim - pdim

    @staticmethod
    def _rising(st):
        """Side to trade = the DOMINANT (on-top) line, only while it's RISING, else None."""
        dip, dim, gs, rs = st
        if dip >= dim:
            return "BUY" if gs > 0 else None
        return "SELL" if rs > 0 else None

    @staticmethod
    def _reversal(st, stack_dir):
        """Confirmed reversal against stack_dir = the OPPOSITE line is now on top AND rising."""
        dip, dim, gs, rs = st
        if stack_dir == "BUY":
            return "SELL" if (dim > dip and rs > 0) else None      # red took over + rising
        return "BUY" if (dip > dim and gs > 0) else None           # green took over + rising

    def _reset(self):
        self._rec_done = False; self._cd = None; self._stack_dir = None; self._rec_dir = None

    # ---- morning session window, in Pakistan time (PKT = UTC+5) ----
    def _start_hour(self): return int(getattr(self.config, "DIREC_START_HOUR", 8))
    def _flat_hour(self):  return int(getattr(self.config, "DIREC_FLAT_HOUR", 14))
    def _in_window(self, now):
        """True while the PKT clock is in [start, flat). None time -> fail open (trade)."""
        if now is None:
            return True
        ph = ((int(now) // 3600) + 5) % 24                         # UTC epoch -> PKT hour
        return self._start_hour() <= ph < self._flat_hour()

    def evaluate(self, ctx):
        legs = max(1, int(self._p("max_trades", "MAX_TRADES")))     # initial legs (basket-legs setting)
        total = legs + legs + self.recovery_extra                  # stuck legs + recovery legs
        target = float(self._p("profit_target", "PROFIT_TARGET") or 2.0)
        now = getattr(getattr(ctx, "tick", None), "time", None)

        # 0) SESSION WINDOW (PKT): outside it, FORCE-FLAT (close everything, win or lose)
        #    and open nothing — so no stack is ever carried into the risky afternoon/news.
        if not self._in_window(now):
            if ctx.count:
                self._reset()
                return Decision.close("session end")
            return Decision.hold("outside session window")

        # 1) Combined take-profit on the whole stack (both baskets together).
        if ctx.count and ctx.pnl >= target:
            self._reset()
            return Decision.close("target")

        # 2) Flat -> open a fresh initial basket whenever the dominant line is rising
        #    (Option B: no per-run cap, so it reopens after every target through an uptrend).
        if ctx.count == 0:
            self._reset()
            st = self._state(ctx)
            if st is None:
                return Decision.hold("warming up")
            side = self._rising(st)
            if side is None:
                return Decision.hold("no rising line")
            self._stack_dir = side
            return Decision.open(side, self.lot_for(1))

        if self._stack_dir is None:                                # defensive (e.g. restart mid-stack)
            self._stack_dir = ctx.direction
        st = self._state(ctx)

        # 3) Before the recovery: watch for a confirmed reversal; else top up the initial legs.
        if not self._rec_done:
            if st is not None:
                rev = self._reversal(st, self._stack_dir)
                if rev is not None:
                    if self._cd is None:
                        self._cd = now
                    elif now is not None and now - self._cd >= self.recovery_cooldown:
                        self._rec_done = True; self._rec_dir = rev; self._cd = None
                        return Decision.add(rev, self.lot_for(ctx.count + 1))   # first recovery leg
                else:
                    self._cd = None
            if ctx.count < legs:
                return Decision.add(self._stack_dir, self.lot_for(ctx.count + 1))
            return Decision.hold("holding initial basket")

        # 4) Recovery in progress -> fill the bigger opposite basket, then hold for the combined target.
        if ctx.count < total and self._rec_dir is not None:
            return Decision.add(self._rec_dir, self.lot_for(ctx.count + 1))
        return Decision.hold("holding hedge for recovery")

    def params(self):
        p = {}
        try:
            p = super(DiCrossFlat, self).params()
        except Exception:
            p = {}
        p["MODE"] = "hedge-recovery (reopen on every target)"
        p["TREND"] = f"DMI DI — LIVE bar ({self._tf()}, p{self._di_period()})"
        p["ON_REVERSE"] = f"hold + add bigger opposite basket (+{self.recovery_extra} legs)"
        p["CONFIRM"] = f"opposite line on top + rising, held {self.recovery_cooldown}s"
        p["EXIT"] = "whole stack at combined +$ target"
        p["SESSION"] = f"{self._start_hour():02d}:00–{self._flat_hour():02d}:00 PKT, force-flat after"
        p["SAFETY"] = "no stop — demo only; use daily caps + session window"
        return p
