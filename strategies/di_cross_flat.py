"""
Strategy — "DI Live Cross FLAT (DMI)"

The FLAT-mode (momentum-gate) variant of DI Live Cross, promoted to its own strategy —
the best DMI configuration found in tick-replay testing on real gold data. It reuses ALL
of DiCrossScalp's live-forming-bar DMI machinery, but bakes in FLAT mode and reads its own
DIFLAT_* config so it never clashes with "DI Live Cross (DMI)".

WHAT IT DOES
  Reads DI+ (green) / DI- (red) on the LIVE forming bar (default M15). It only HOLDS a
  basket while the DOMINANT (on-top) DI line is RISING:
      green on top & rising -> BUY        red on top & rising -> SELL
  The instant that leading line turns DOWN, it CLOSES the basket to FLAT (reason 'flat')
  and does NOT flip. It stays flat — no new baskets — until a DI line is rising again,
  then trades that side. So it trades only clean rising-momentum phases and SITS OUT the
  choppy turning zones instead of flip-flopping through them (which is what whipsaws and
  bleeds spread). An optional reopen cooldown waits N seconds after any close before
  opening again; an optional ADX filter gates opens only.

WHY IT'S A SEPARATE STRATEGY
  In testing (M15, sensitivity 2) this FLAT gate roughly halved the live loss vs the
  flip+converge version by cutting ~half the churn, and beat DI Trend Scalp head-to-head
  once daily caps were applied. It is the best DMI variant — worth its own slot.

HONEST CAVEAT — still a negative-edge basket scalp.
  Tick-replay over a full month: even fully optimized this is PF ~0.6 (a net loser); no
  timeframe, sensitivity, cooldown or hour-of-day makes gold basket-scalping profitable.
  The caps below make it a BOUNDED loser, not a winner. Pair it with the engine's
  DAILY_PROFIT_TARGET (e.g. $15) and DAILY_LOSS_LIMIT (e.g. $50) to bound the day — that
  combo held the month to ~-$13/day with worst-day ~-$100 in testing (still red). The
  worst day can exceed a tiny account, so DEMO ONLY; 0.01 lot.
"""

from .di_cross_scalp import DiCrossScalp


class DiCrossFlat(DiCrossScalp):
    key = "di_cross_flat"
    name = "DI Live Cross FLAT (DMI)"
    description = ("Momentum gate on the LIVE DMI: holds a basket only while the dominant "
                   "DI line is RISING; on a turn it closes to FLAT (no flip) and waits for "
                   "a line to rise again. Sits out the choppy turns instead of flip-"
                   "flopping. Pair with daily profit-target + loss-limit. Demo only.")

    # ---- own config namespace (DIFLAT_*) so it never clashes with DI Live Cross ----
    def _tf(self):            return str(getattr(self.config, "DIFLAT_TF", "M15") or "M15").strip().upper()
    def _di_period(self):     return max(2, int(getattr(self.config, "DIFLAT_DI_PERIOD", 14) or 14))
    def _turn_bars(self):     return max(1, int(getattr(self.config, "DIFLAT_TURN_BARS", 2) or 2))
    def _reopen_cooldown(self):return max(0, int(getattr(self.config, "DIFLAT_REOPEN_COOLDOWN", 0) or 0))
    def _use_adx(self):       return bool(getattr(self.config, "DIFLAT_USE_ADX", False))
    def _adx_min(self):       return float(getattr(self.config, "DIFLAT_ADX_MIN", 20.0) or 0.0)
    def _max_per_run(self):   return max(0, int(getattr(self.config, "DIFLAT_MAX_PER_RUN", 1) or 0))

    # ---- FLAT is this strategy's identity; the flip-mode knobs are fixed off ----
    def _flat_on_turn(self):  return True
    def _turn_flip(self):     return True       # needed so slopes compute (FLAT branch runs first)
    def _converge(self):      return False
    def _caution_trim(self):  return False
    def _flip_cooldown(self): return 0
