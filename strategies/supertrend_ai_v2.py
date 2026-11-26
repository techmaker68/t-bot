"""
Strategy — "SuperTrend AI v2 (filtered)"

v2 of the LuxAlgo SuperTrend-AI (clustering) strategy, with the improvements worked out
with the user. Same adaptive trailing-stop DIRECTION as v1 (reuses the _STAI model), but:

  1) SIGNAL TIMING knob (STAIV2_SIGNAL_MODE):
       "close"    = act on the CONFIRMED signal at the bar close (non-repainting).
       "intrabar" = act the moment live price crosses the committed stop (the indicator's
                    live "flash"), reading the forming bar. Repaints — your choice.

  2) ENTRY FILTERS (gate NEW entries only; never block an exit):
       a) REQUIRE_STEP — only open when the trailing stop is STEPPING in the trade's
          direction, not FLAT. A flat stop = price not making new extremes (chop/pullback);
          skip those. (Read straight off the _STAI flat flag.)
       b) DI_FILTER — confirm with the DMI: only take a BUY when the DI gap is WIDENING
          bullish (buyers strengthening), a SELL when it's widening bearish. Skips the
          case the user flagged: the stop says "sell" at the lows while DI- is already
          rolling over (sellers exhausting) -> would open a basket straight into a reversal.

  3) EXIT = FIXED, not the flip. Uses the STANDARD dashboard basket controls (Basket profit
     target / Basket stop / Trailing), engine-managed like every other basket. Unlike v1 there
     is NO ride-to-flip exit: a trade/basket closes at the dashboard target/stop (or trailing).

  4) STRUCTURE knob (STAIV2_STRUCTURE): "single" (one position) or "basket" (stack legs).

HONEST NOTE: a fixed TP = capped win = negative skew, the shape our research shows
struggles to reach PF 1 on gold. The whole point of the entry filters is to test whether
they beat that. DEMO / STUDY until a walk-forward backtest says otherwise.
"""

from .supertrend_ai import SupertrendAI
from .base import Decision


class SupertrendAIv2(SupertrendAI):
    key = "supertrend_ai_v2"
    name = "SuperTrend AI v2 (filtered)"
    adx_min = 0                              # the ST-AI + our filters ARE the gate
    description = ("SuperTrend AI with a candle-close/intrabar timing switch, entry filters "
                  "(trade only when the trailing stop is STEPPING, not flat; DI must confirm "
                  "momentum isn't fading), a fixed $ take-profit/stop (NOT the flip), and a "
                  "single-vs-basket switch. Entry filters block the reversal trap; exit is "
                  "fixed. Demo / study.")

    # v2 defaults (confirm via filters, not the slow MA-cross confirm of the base)
    confirm_checks = 1
    entry_buffer = 0.0
    max_stretch = 0.0

    def __init__(self, config):
        super().__init__(config)
        self._wait_reason = None    # specific reason the entry is being held (for the dashboard)
        self._last_log = None       # last line logged (so the terminal log prints only on changes)
        self._last_entry_kind = None  # "trend" or "reversion" — what produced the last entry signal
        self._conv_armed = True       # convergence fires once, then disarms until the lines diverge
        self._last_trend_dir = None   # last RAW ST-AI direction, to log flips (compare vs the chart)
        self._trail_peak = None       # favorable price extreme since entry (ATR chandelier trail)
        self._trail_peak_pnl = None   # peak floating $ since entry (dollar give-back trail)

    # ---- knobs (all live-editable via config / dashboard) ----
    def _mode(self):        return str(getattr(self.config, "STAIV2_SIGNAL_MODE", "close") or "close").lower()
    def _structure(self):   return str(getattr(self.config, "STAIV2_STRUCTURE", "single") or "single").lower()
    def _require_step(self):return bool(getattr(self.config, "STAIV2_REQUIRE_STEP", True))
    def _di_on(self):       return bool(getattr(self.config, "STAIV2_DI_FILTER", True))
    def _di_tf(self):       return str(getattr(self.config, "STAIV2_DI_TF", "M5") or "M5")
    def _di_period(self):   return max(2, int(getattr(self.config, "STAIV2_DI_PERIOD", 14) or 14))
    def _legs(self):        return max(1, int(getattr(self.config, "STAIV2_MAX_LEGS", 6) or 6))
    def _start_hour(self):  return int(getattr(self.config, "STAIV2_START_HOUR", 0) or 0)
    def _flat_hour(self):   return int(getattr(self.config, "STAIV2_FLAT_HOUR", 24) or 24)

    def _in_window(self, ctx):
        """True if within the PKT session window [start, flat). 0..24 = all hours (off)."""
        s = self._start_hour(); e = self._flat_hour()
        if s <= 0 and e >= 24:
            return True
        t = getattr(getattr(ctx, "tick", None), "time", None)
        if t is None:
            return True
        ph = ((int(t) // 3600) + 5) % 24      # UTC -> PKT
        return s <= ph < e

    def _trail_mode(self):  return str(getattr(self.config, "STAIV2_TRAIL", "off") or "off").lower()
    def _chand_mult(self):  return abs(float(getattr(self.config, "STAIV2_CHAND_MULT", 3.0) or 3.0))
    def _chand_period(self):return max(2, int(getattr(self.config, "STAIV2_CHAND_PERIOD", 14) or 14))
    def _trail_arm(self):   return abs(float(getattr(self.config, "STAIV2_TRAIL_ARM", 1.0) or 1.0))
    def _trail_give(self):  return abs(float(getattr(self.config, "STAIV2_TRAIL_GIVE", 0.75) or 0.75))
    def _trail_floor(self): return abs(float(getattr(self.config, "STAIV2_TRAIL_FLOOR", 0.25) or 0.25))

    def _dollar_trail_exit(self, ctx):
        """DOLLAR give-back trailing: once floating profit peaks >= arm, close if it falls `give`
        below that peak (floored at `floor`, so it NEVER gives a winner back to a loss). Immune to
        ATR — banks a +$10 peak at ~peak-give regardless of volatility. Uses ctx.pnl ($)."""
        pnl = getattr(ctx, "pnl", 0.0) or 0.0
        if self._trail_peak_pnl is None:
            self._trail_peak_pnl = pnl
        self._trail_peak_pnl = max(self._trail_peak_pnl, pnl)
        if self._trail_peak_pnl >= self._trail_arm():
            locked = max(self._trail_peak_pnl - self._trail_give(), self._trail_floor())
            if pnl <= locked:
                return Decision.close("dollar trail")
        return None

    def _chandelier_exit(self, ctx):
        """ATR chandelier trailing stop: for a long, stop = (highest price since entry) -
        mult*ATR, ratcheting UP; close when live price hits it. Mirror for a short. Caps the loss
        (initial stop = entry - mult*ATR) and locks the move as it runs, scaling to volatility."""
        side = ctx.direction
        if side not in ("BUY", "SELL"):
            return None
        atr = ctx.atr_at(self._chand_period(), getattr(self.config, "TIMEFRAME", "M5"))
        if not atr:
            return None
        mult = self._chand_mult(); px = ctx.mid
        if self._trail_peak is None:
            self._trail_peak = px
        if side == "BUY":
            self._trail_peak = max(self._trail_peak, px)
            if px <= self._trail_peak - mult * atr:
                return Decision.close("chandelier trail")
        else:
            self._trail_peak = min(self._trail_peak, px)
            if px >= self._trail_peak + mult * atr:
                return Decision.close("chandelier trail")
        return None

    def _reversion_mode(self): return str(getattr(self.config, "STAIV2_FLAT_REVERSION", "off") or "off").lower()
    def _converge_gap(self):   return abs(float(getattr(self.config, "STAIV2_DI_CONVERGE_GAP", 8.0) or 8.0))

    def _reversion_signal(self, ctx, trend_dir):
        """Direction for a flat-section reversion trade, or None.
          'cross'    -> a FRESH DI+/DI- cross: trade the side now taking control (BUY if DI+
                        just crossed above DI-, SELL if DI- crossed above DI+).
          'converge' -> the DI lines have CONVERGED (|gap| below the threshold AND narrowing):
                        fade the stalled trend (open opposite trend_dir).
        trend_dir = the ST-AI trend being faded ('BUY'/'SELL'). 'off' -> None."""
        mode = self._reversion_mode()
        if mode not in ("cross", "converge"):
            return None
        dip, dim, gap, gap_prev = self._dmi(ctx, self._di_tf(), self._di_period())
        if gap is None or gap_prev is None:
            return None
        if mode == "cross":
            if gap > 0 and gap_prev <= 0:
                return "BUY"
            if gap < 0 and gap_prev >= 0:
                return "SELL"
            return None
        # converge = lines actively COMING TOGETHER: close (|gap| < threshold) AND still
        # NARROWING (|gap| < |gap_prev|). Fires every bar while they keep narrowing (Case 1:
        # re-open while still converging). Stops the moment they go PARALLEL / same-direction
        # or DIVERGE (gap no longer narrowing) = Case 2: no trade. trend_dir is faded.
        thr = self._converge_gap()
        if abs(gap) < thr and abs(gap) < abs(gap_prev):
            return "SELL" if trend_dir == "BUY" else "BUY"
        return None

    # ---- exit = FIXED, via the STANDARD dashboard basket controls (Basket profit target /
    #      Basket stop / Trailing), engine-managed exactly like every other basket strategy.
    #      We do NOT override profit_target/basket_stop here: the engine ASSIGNS them from the
    #      dashboard (engine.py), so they must stay plain assignable attributes (inherited). ----
    @property
    def flip_exit(self):     return False    # v2: fixed exit via dashboard target/stop, never ride-to-flip
    # structure knob -> position count. These are NOT assigned by the engine, so a read-only
    # property is safe (verified: engine assigns only basket_stop/profit_target).
    @property
    def max_trades(self):    return 1 if self._structure() == "single" else self._legs()
    @property
    def burst_open(self):    return 1 if self._structure() == "single" else self._legs()

    def signal(self, ctx):
        """SuperTrend-AI direction + v2 entry filters. Returns BUY/SELL to OPEN, or None to
        stay flat. Sets self._wait_reason to the specific reason when it blocks (for the UI)."""
        self._wait_reason = None
        base = super().signal(ctx)           # steps the _STAI model; returns override or BUY/SELL/None
        if base is None:
            self._wait_reason = "waiting — ST-AI warming up / no direction"
            return None
        if getattr(ctx, "trend_override", None) in ("BUY", "SELL"):
            return base                       # manual pin wins — no filters

        st = self._stai
        dir_ = base

        # (1) INTRABAR: recompute the adaptive stop on the STILL-FORMING bar each tick and flip
        #     the moment live price crosses it -> matches the indicator's live flash (no lag).
        if self._mode() == "intrabar":
            tf = getattr(self.config, "TIMEFRAME", "M5")
            lb = ctx.live_bars_at(tf, 1) if hasattr(ctx, "live_bars_at") else None
            fb = lb[-1] if lb else None
            if fb is not None:
                los = st.peek(fb["high"], fb["low"], fb["close"])
                if los is not None:
                    dir_ = "BUY" if los == 1 else "SELL"
            elif st.a_lower is not None and st.a_upper is not None:   # no live-bar source -> tick vs committed stop
                if st.a_os == 1 and ctx.mid < st.a_lower:
                    dir_ = "SELL"
                elif st.a_os == 0 and ctx.mid > st.a_upper:
                    dir_ = "BUY"

        # LOG a RAW trend flip (dir_ here is the live ST-AI direction, before the entry filters)
        # with a timestamp + price, to the terminal and staiv2_flips.log — for comparing the
        # bot's flip timing against the Vela chart.
        if self._last_trend_dir is None:
            self._last_trend_dir = dir_
        elif dir_ != self._last_trend_dir:
            self._log_flip(ctx, self._last_trend_dir, dir_)
            self._last_trend_dir = dir_

        # (2) REQUIRE_STEP: only open while the trailing stop is actively STEPPING in the
        #     trade's direction (rising for a BUY, falling for a SELL). step_dir is +1/-1 only
        #     on a real step within a leg; it is 0 on a FLAT bar AND on the FLIP bar — so this
        #     blocks both, and waits until the line genuinely moves (not just "not flat").
        if self._require_step():
            want = 1 if dir_ == "BUY" else -1
            if getattr(st, "step_dir", 0) != want:
                # Stop is flat / fresh flip -> normally sit out. OPTIONAL FLAT-REVERSION: if a
                # fresh DI cross happens during this flat, the trend is stalling and control is
                # changing hands -> trade the REVERSION in the direction of the crossing line.
                rev = self._reversion_signal(ctx, base)
                if rev is not None:
                    self._wait_reason = None
                    self._last_entry_kind = "reversion"
                    return rev
                self._wait_reason = "waiting — stop not stepping yet (flat / fresh flip)"
                return None

        # (3) DI confirmation: block ONLY when the trade's DI momentum is FADING (the trend's
        #     own DI line rolling over against it) — NOT merely "not accelerating". A steady or
        #     building trend (gap flat or widening) still enters; only a turning-against DI skips.
        if self._di_on():
            dip, dim, gap, gap_prev = self._dmi(ctx, self._di_tf(), self._di_period())
            if gap is not None and gap_prev is not None:
                if dir_ == "BUY" and gap < gap_prev:         # DI+ gap falling = buyers fading
                    self._wait_reason = "waiting — DI fading (buyers losing control)"
                    return None
                if dir_ == "SELL" and gap > gap_prev:        # DI- gap shrinking = sellers fading
                    self._wait_reason = "waiting — DI fading (sellers losing control)"
                    return None
        self._last_entry_kind = "trend"
        return dir_

    def evaluate(self, ctx):
        """Replace the base's generic 'waiting for a trend' hold with the SPECIFIC reason the
        v2 entry filters blocked (so the dashboard shows WHY it waits), and emit a short
        terminal log on an entry or a change of reason."""
        # SESSION WINDOW: outside the PKT window, force-flat and open nothing.
        if not self._in_window(ctx):
            self._trail_peak = None
            if ctx.count:
                return Decision.close("session end")
            return Decision.hold("outside session window")
        # reset the trailing peaks when flat; apply the trailing exit when a basket is open.
        tm = self._trail_mode()
        if ctx.count == 0:
            self._trail_peak = None; self._trail_peak_pnl = None
        elif tm == "chandelier":
            ce = self._chandelier_exit(ctx)
            if ce is not None:
                self._log_decision(ce); return ce
        elif tm == "dollar":
            ce = self._dollar_trail_exit(ctx)
            if ce is not None:
                self._log_decision(ce); return ce
        d = super().evaluate(ctx)
        # when a trailing exit manages the trade, ignore the fixed +$ TARGET (let the trail ride);
        # the basket stop still fires as a hard backstop.
        if (tm in ("chandelier", "dollar") and d is not None
                and d.kind == Decision.CLOSE and getattr(d, "reason", None) == "target"):
            d = Decision.hold("trail riding")
        if (ctx.count == 0 and d is not None and d.kind == Decision.HOLD
                and getattr(self, "_wait_reason", None)):
            d = Decision.hold(self._wait_reason)
        self._log_decision(d)
        return d

    def _log_decision(self, d):
        """Print ONE short line on an ENTRY or when the wait-reason changes (not every ~1s
        tick), so the trigger is watchable in the terminal without spamming it."""
        try:
            if d is not None and d.kind == Decision.OPEN:
                st = self._stai
                line = (f"OPEN {d.direction}  (ST-AI {'BUY' if st.a_os == 1 else 'SELL'}, "
                        f"step_dir={getattr(st, 'step_dir', 0)}, flat={getattr(st, 'flat', None)}, "
                        f"mode={self._mode()})")
            elif d is not None and d.kind == Decision.HOLD and getattr(self, "_wait_reason", None):
                line = self._wait_reason
            else:
                return
            if line != self._last_log:
                self._last_log = line
                import datetime as _dt
                print(f"[{_dt.datetime.now():%H:%M:%S}] [ST-AI v2] {line}", flush=True)
        except Exception:
            pass

    def _log_flip(self, ctx, old, new):
        """Append one timestamped line on every RAW ST-AI trend flip, to the terminal AND
        <bot>/staiv2_flips.log, so flip timing can be compared against the Vela chart later."""
        try:
            import datetime as _dt, os as _os
            px = getattr(ctx, "mid", None)
            pxs = f"{px:.3f}" if isinstance(px, (int, float)) else "n/a"
            bt = int(getattr(getattr(ctx, "tick", None), "time", 0) or 0)
            bar = _dt.datetime.fromtimestamp((bt // 300) * 300).strftime("%H:%M") if bt else "?"
            ts = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            sym = getattr(self.config, "SYMBOL", "")
            line = (f"{ts}  TREND FLIP {old or '—'} -> {new or 'FLAT'}  price {pxs}  "
                    f"(M5 bar {bar}, {self._mode()}, {sym})")
            print(f"[ST-AI v2] {line}", flush=True)
            path = _os.path.join(_os.path.dirname(__file__), "..", "staiv2_flips.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def params(self):
        p = {
            "DIRECTION": "SuperTrend AI (adaptive clustering)",
            "SIGNAL_TIMING": "intrabar (live flash)" if self._mode() == "intrabar" else "candle close (confirmed)",
            "STRUCTURE": "single position" if self._structure() == "single" else f"basket up to {self._legs()} legs",
            "ENTRY_STEP_FILTER": "ON — only when the stop is stepping" if self._require_step() else "off",
            "ENTRY_DI_FILTER": (f"ON — DMI({self._di_period()}) on {self._di_tf()} must confirm"
                                if self._di_on() else "off"),
            "EXIT": f"FIXED — dashboard Basket target (+${self.profit_target:.2f}) / stop "
                    f"(${self.basket_stop:.2f}) / trailing; NOT the flip",
            "SAFETY": "demo/study — fixed-TP (capped win) shape; validate by walk-forward",
        }
        return p
