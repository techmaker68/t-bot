"""
Strategy — "SuperTrend AI v3 (strength-ride + ratchet lock)"

The backtest-validated TREND RIDE. Same adaptive SuperTrend DIRECTION as v1/v2 (reuses
the _STAI clustering model), but a completely different SHAPE from the basket scalpers:

  • ONE position at a time — a trend RIDE, not a basket. Enter in the ST-AI direction,
    ONE trade per trend leg (flip-to-flip). No stacking, no grid, no hedge.

  • STRENGTH FILTER (the key lever): only OPEN when the ST-AI signal STRENGTH (LuxAlgo's
    0–9 score, the number on each chart arrow) is >= STAIV3_STR_MIN. The weak flips are the
    chop whipsaws that bleed a ride to death; filtering them is what turns gold positive.

  • MILESTONE / RATCHET LOCK on the exit: ride the winner, but once floating profit PEAKS
    past STAIV3_ARM, close when it gives back STAIV3_GIVEBACK from that peak. The floor only
    ratchets UP (peak only rises), so a deep winner can never round-trip back to break-even —
    the exact problem the plain ST-AI flip-exit has (the line lags, so price rallies all the
    way back to it before you exit). GIVEBACK = ARM reproduces the milestone ladder
    (+$2 -> lock BE, +$4 -> lock +$2, +$6 -> lock +$4 ...).

  • HARD STOP (STAIV3_HARD_STOP): a catastrophe stop for when price runs against the entry
    before the laggy line flips. A stop is mandatory on a ride.

  • ONE-TRADE-PER-LEG GUARD: after a lock/stop exit we do NOT re-open into the same ongoing
    trend — we wait for the next ST-AI flip. After a flip exit we ride the new leg at once.

EXIT = entirely these knobs (lock / hard-stop / flip). v3 does NOT use the dashboard Basket
profit-target / Basket stop / Trailing Profit controls (it manages its own single-position
exit). The standard Lot / symbol / timeframe controls DO apply (direction is on config.TIMEFRAME).

VALIDATION (session research, gold XAUUSD, 0.01 lot): ST-AI ride + strength>=4 + ratchet
arm$4/give$4 was the FIRST gold config to pass BOTH walk-forward (4/4 quarters positive) AND
a COLD out-of-sample on fresh Exness data (PF 1.49 in-sample 1.42). Spread-robust to $0.50.
Evidence is still THIN (44–92 OOS trades) — DEMO / forward-test at 0.01 lot, do NOT scale.
"""

from .supertrend_ai import SupertrendAI
from .base import Strategy, Decision


class SupertrendAIv3(SupertrendAI):
    key = "supertrend_ai_v3"
    name = "SuperTrend AI v3 (strength-ride + ratchet lock)"
    adx_min = 0                      # ST-AI direction + the strength filter ARE the gate
    description = ("Single-position trend RIDE on the SuperTrend-AI direction: one trade per "
                  "trend leg (flip-to-flip), gated by the ST-AI signal STRENGTH (only strong "
                  "signals), exited by a ratcheting milestone LOCK (bank the peak, never round-"
                  "trip to break-even) plus a hard catastrophe stop. The first gold config to "
                  "pass walk-forward AND cold out-of-sample. DEMO / forward-test only — thin "
                  "sample, do not scale lots.")

    # single position, no basket / burst / cool-off (override the GridBasketScalp parent)
    max_trades       = 1
    burst_open       = 0
    manages_own_grid = True
    new_basket_delay = 0.0
    hedge            = False

    def __init__(self, config):
        super().__init__(config)
        self._peak        = None     # peak floating $ since the current entry
        self._leg_dir     = None     # direction of the last leg TAKEN (one-trade-per-leg guard)
        self._wait_reason = None     # specific hold reason for the dashboard
        self._last_log    = None     # de-dupe the terminal log line

    # ─── knobs (all live-editable via config / dashboard) ───
    def _strmin(self):   return int(getattr(self.config, "STAIV3_STR_MIN", 4) or 0)
    def _arm(self):      return float(getattr(self.config, "STAIV3_ARM", 4.0) or 0.0)
    def _giveback(self): return float(getattr(self.config, "STAIV3_GIVEBACK", 4.0) or 0.0)
    def _from_entry(self): return bool(getattr(self.config, "STAIV3_LOCK_FROM_ENTRY", False))

    def _hardstop(self):
        """Catastrophe stop as a NEGATIVE $ level; 0 = off. Sign-tolerant (−8 or 8 both mean −8)."""
        v = float(getattr(self.config, "STAIV3_HARD_STOP", -8.0) or 0.0)
        return -abs(v) if v != 0 else 0.0

    # Reuse SupertrendAI.signal() for the ST-AI direction + strength (it advances the _STAI
    # model on each new bar and sets self._stai_strength). Bypass SupertrendAI.decide()'s basket
    # STRENGTH selector — v3 does its own strength gate in evaluate() with STAIV3_STR_MIN.
    def decide(self, ctx):
        return super(SupertrendAI, self).decide(ctx)   # -> Strategy.decide (evaluate + shared gates, off)

    def evaluate(self, ctx):
        want = self.signal(ctx)                 # advances _STAI; 'BUY'/'SELL'/None (manual pin aware)
        strength = self._stai_strength

        # ── manage an OPEN ride ──
        if ctx.count:
            pos_dir = ctx.direction
            pnl = ctx.pnl
            # peak = best floating $ since entry, floored at 0 (entry = break-even), so the
            # CHANDELIER trail cuts a never-profitable loser at ~ -$GIVEBACK (matches backtest).
            if self._peak is None:
                self._peak = 0.0
            if pnl > self._peak:
                self._peak = pnl
            arm = self._arm(); gb = self._giveback(); hs = self._hardstop()
            # 1) opposite ST-AI flip -> exit and ride the NEW leg immediately
            if want in ("BUY", "SELL") and want != pos_dir:
                self._leg_dir = pos_dir          # new dir != last leg -> re-enter next tick
                return self._log(Decision.close("trend flip"))
            # 2) profit LOCK — two modes, both close when profit gives back $GIVEBACK from its
            #    peak (the peak only ratchets UP):
            #      RATCHET (default)   — the trail only ARMS once profit peaks past $ARM. Below
            #                            $ARM there is no trail (ride to stop/flip).
            #      CHANDELIER (from_entry=ON) — the $GIVEBACK trail is LIVE FROM ENTRY (no arm
            #                            gate), so it also cuts a loser at ~ -$GIVEBACK. Ignores ARM.
            from_entry = self._from_entry()
            lock_on = gb > 0 and (from_entry or arm > 0)
            if lock_on:
                threshold = 0.0 if from_entry else arm
                if self._peak >= threshold and pnl <= self._peak - gb:
                    self._leg_dir = pos_dir
                    return self._log(Decision.close("chandelier" if from_entry else "ratchet lock"))
            # 3) catastrophe stop
            if hs < 0 and pnl <= hs:
                self._leg_dir = pos_dir
                return self._log(Decision.close("hard stop"))
            return Decision.hold(f"riding {pos_dir} {pnl:+.2f} (peak {self._peak:+.2f})")

        # ── FLAT: maybe open a new leg ──
        self._peak = None
        if want not in ("BUY", "SELL"):
            return Decision.hold("waiting — ST-AI warming up / no direction")
        # one-trade-per-leg: only a FRESH flip (direction changed vs the last leg) opens
        if want == self._leg_dir:
            return Decision.hold(f"waiting next flip (rode {self._leg_dir} already)")
        # STRENGTH gate — the key filter. A weak flip is consumed (we won't retry this leg).
        smin = self._strmin()
        if smin > 0 and (strength is None or strength < smin):
            self._leg_dir = want
            shown = "n/a" if strength is None else str(strength)
            return Decision.hold(f"weak signal {shown}<{smin} — skip this leg")
        # OPEN the ride
        self._leg_dir = want
        return self._log(Decision.open(want))

    def _log(self, d):
        """One short terminal line on an OPEN/CLOSE (de-duped), so the ride is watchable."""
        try:
            if d.kind == Decision.OPEN:
                line = (f"OPEN {d.direction}  (ST-AI {d.direction}, strength {self._stai_strength}, "
                        f"str>={self._strmin()})")
            elif d.kind == Decision.CLOSE:
                line = f"CLOSE {d.reason}"
            else:
                return d
            if line != self._last_log:
                self._last_log = line
                import datetime as _dt
                print(f"[{_dt.datetime.now():%H:%M:%S}] [ST-AI v3] {line}", flush=True)
        except Exception:
            pass
        return d

    def params(self):
        return {
            "DIRECTION": "SuperTrend AI (adaptive clustering), one trade per leg",
            "STRENGTH_FILTER": f"strength >= {self._strmin()}" if self._strmin() > 0 else "off (take every flip)",
            "LOCK": (f"CHANDELIER: trail ${self._giveback():.2f} from entry" if self._from_entry()
                     else (f"ratchet: arm ${self._arm():.2f}, give-back ${self._giveback():.2f}"
                           if self._arm() > 0 and self._giveback() > 0 else "off (ride to flip only)")),
            "HARD_STOP": f"${self._hardstop():.2f}" if self._hardstop() < 0 else "off",
            "EXIT": "first of {opposite flip, ratchet lock, hard stop} — NOT the dashboard basket controls",
            "LOT": getattr(self.config, "LOT", 0.01),
            "SAFETY": "demo / forward-test — thin sample, do NOT scale lots",
        }
