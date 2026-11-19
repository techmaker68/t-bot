"""
Strategy — "DI Live Cross Recovery (DMI)"

RIDE-TO-CROSS variant (replaces the old hedge-martingale that this slot used to run).
This is the only DMI configuration that PASSED a 3-month walk-forward on real gold ticks
(PF 1.14 / 2.06 / 1.18 across Aug / Sep / Oct 2026, positive EVERY month) — the same
"ride a trend to its reversal" edge as the validated Trend Rider, re-derived off the DI
cross. It reuses DI Live Cross FLAT's live-forming-bar DMI signal and its DIFLAT_* config,
and the morning-session knobs (DIREC_START_HOUR / DIREC_FLAT_HOUR) added for this slot.

WHAT IT DOES
  1. Open a basket (basket-legs setting, default/best = 1) when the DOMINANT (on-top) DI
     line is RISING  (green on top & rising -> BUY, red on top & rising -> SELL).
  2. RIDE it — no +$2 cap, no trailing, no stacking. The basket's legs are opened in ONE
     burst at entry (the engine's basket-legs setting); nothing is added after.
  3. EXIT the whole basket the moment the OPPOSITE DI line CROSSES over and becomes
     dominant (a true trend reversal) — close at the cross whether that is profit OR loss.
     That is where the edge lives: capped-nothing winners (avg win >> avg loss, 2.6:1).
  4. Stay flat for the reopen cooldown (DIFLAT_REOPEN_COOLDOWN, best = 120s), then take the
     next rising line. Trades only inside the PKT session window; force-flat outside it.

CONTROLS IT RUNS ON (all existing knobs — nothing new added)
  - Timeframe / DI period / turn-sensitivity : DIFLAT_TF (M15) / DIFLAT_DI_PERIOD (14) /
    DIFLAT_TURN_BARS (2)
  - Legs per basket                          : the engine "basket-legs" burst (BASKET_BURST;
                                               0 -> this strategy's burst_open = 1) — best = 1
  - Reopen cooldown                          : DIFLAT_REOPEN_COOLDOWN — best = 120s
  - Session window (PKT = UTC+5)             : DIREC_START_HOUR (8) .. DIREC_FLAT_HOUR (14),
                                               force-flat outside
  - Daily profit target                      : the engine's DAILY_PROFIT_TARGET — best = $15
  - Exit                                     : DI line cross (opposite line becomes dominant)
  - ADX                                      : off (ADX and the cross are the same event)

HONEST CAVEAT — validated on 3 months, not yet live-proven.
  The 3-month pass means "worth a real test", not "proven forever" (Trend Rider has 4
  quarters behind it; this has 3 months). September (PF 2.06) carries the average — the
  honest baseline is ~1.15, not 1.4. The cross exit is a MARKET order at the reversal,
  where spread widens; the backtest used a flat $0.24 spread, so real slippage will eat
  some of a thin cushion. Worst day in test: ~-$37 at 1 leg, ~-$74 at 2 legs. DEMO FIRST,
  1 leg; keep the engine's daily caps on. 0.01 lot.
"""

from .di_cross_flat import DiCrossFlat
from .base import Decision


class DiCrossRecovery(DiCrossFlat):
    key = "di_cross_recovery"
    name = "DI Live RIDE Cross  (DMI)"
    new_basket_delay = 0.0
    confirm_checks = 1
    burst_open = 1             # default basket = 1 leg (safe); the engine's basket-legs
                               # control (BASKET_BURST) overrides it, capped at max_trades
    description = ("Ride-to-cross: opens on a rising dominant DI line and RIDES (no +$ cap) "
                   "until the opposite line crosses over, closing the whole basket at the "
                   "reversal — profit or loss. Trades a PKT morning window, force-flat "
                   "after. The only DMI config that passed a 3-month walk-forward. Demo "
                   "first, 1 leg; keep daily caps on.")

    def __init__(self, config):
        super().__init__(config)
        self._stack_dir = None      # direction of the basket currently being ridden
        # self._last_close is defined by the base (reopen-cooldown timer); reused here.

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
    def _dominant(st):
        """Which DI line is ON TOP right now (the cross state), regardless of slope."""
        dip, dim, _gs, _rs = st
        return "BUY" if dip >= dim else "SELL"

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
        now = getattr(getattr(ctx, "tick", None), "time", None)

        # 0) SESSION WINDOW (PKT): outside it, FORCE-FLAT (close everything, win or lose)
        #    and open nothing — so no ride is ever carried into the risky afternoon/news.
        if not self._in_window(now):
            if ctx.count:
                self._stack_dir = None
                self._last_close = now
                return Decision.close("session end")
            return Decision.hold("outside session window")

        st = self._state(ctx)

        # 1) FLAT -> open a fresh ride when the dominant line is RISING (after the reopen
        #    cooldown). No per-run cap, no +$ cap — the exit is the cross (step 2).
        if ctx.count == 0:
            self._stack_dir = None
            if st is None:
                return Decision.hold("warming up")
            rc = self._reopen_cooldown()
            if (rc > 0 and self._last_close is not None and now is not None
                    and now - self._last_close < rc):
                return Decision.hold("reopen cooldown")
            side = self._rising(st)
            if side is None:
                return Decision.hold("no rising line")
            self._stack_dir = side
            return Decision.open(side, self.lot_for(1))

        if self._stack_dir is None:                                # defensive (restart mid-ride)
            self._stack_dir = ctx.direction
        if st is None:
            return Decision.hold("riding (no fresh read)")

        # 2) RIDE TO THE CROSS: close the whole basket the moment the OPPOSITE line becomes
        #    dominant (a real reversal) — profit OR loss. This is the uncapped winner exit.
        if self._dominant(st) != self._stack_dir:
            self._stack_dir = None
            self._last_close = now
            return Decision.close("cross")

        # 3) STILL IN TREND: just RIDE. The basket's legs are opened in ONE burst at entry
        #    by the engine's basket-legs setting (BASKET_BURST); we never stack more — the
        #    only exit is the cross (step 2) or the session force-flat (step 0).
        return Decision.hold("riding trend")

    def params(self):
        # Built from scratch (NOT the inherited grid/FLAT dict) so the panel shows what this
        # strategy actually does — no misleading +$2 target / ON_TURN / per-run labels.
        reopen = (f"wait {self._reopen_cooldown()}s after a close"
                  if self._reopen_cooldown() > 0 else "off (reopen at once)")
        return {
            "MODE": "ride-to-cross (no +$ cap; exit on DI line cross)",
            "TREND": f"DMI DI — LIVE bar ({self._tf()}, p{self._di_period()})",
            "ENTRY": f"dominant DI line rising (sensitivity {self._turn_bars()} candles)",
            "EXIT": "opposite DI line crosses on top (reversal) — profit or loss",
            "LEGS": "engine basket-legs burst (best 1)",
            "REOPEN_COOLDOWN": reopen,
            "SESSION": f"{self._start_hour():02d}:00–{self._flat_hour():02d}:00 PKT, force-flat after",
            "DAILY_TARGET": "engine DAILY_PROFIT_TARGET (best $15)",
            "ADX": "off (ADX and the cross are the same event)",
            "LOT": self.lot_for(1),
            "SAFETY": "no +$ cap / no baked stop — demo first; keep engine daily caps on",
        }
