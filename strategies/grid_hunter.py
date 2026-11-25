"""
Strategy — "Grid Hunter (one-way — DEMO ONLY)"

A behavioral replica of the "Gold Hunter V9 / Finance Scalper Bot V1" MT5 EA, re-calibrated
from its REAL live trades pulled off the demo account (account 472928389):

    magic 6667 — 3954 opens over ~24h — 100% SELL, 0 BUY — direction NEVER flipped.
    It opened the first sell near the session TOP and spammed sells all the way DOWN,
    each leg scalping a few cents via a tiny take-profit, until the stack margin-called it.

So the real EA is NOT a dual straddle. It commits to ONE side and grids only that side.
This version reproduces that:

  * AUTO side pick (the decoded behavior): commit the side on a PREVIOUS SWING HIGH/LOW
    breakout, confirmed by an EMA trend filter — break below the prior swing low while
    price is under the EMA -> commit SELL; break above the prior swing high while over the
    EMA -> commit BUY. (Or force "buy"/"sell" to match an EA set one way.)
  * Once a side is committed it is HELD until the basket goes flat, then re-picked — it
    never opens the opposite side (no hedging).
  * Same-side legs spam in (SPAM, the real EA) or on a Pip_step move (STEP), up to Max_orders,
    with a tiny per-leg / combined take-profit. No stop.

!!! DANGER — ACCOUNT-KILLER. DEMO / DRY-RUN ONLY. !!!
  Banks on a move that runs its way; the adverse adds (when price retraces into the stack)
  pile unrealized loss and wipe the account on a sustained reversal. No stop by default.

INPUTS (named to match the EA where they map)
  Lot_start (GRIDH_LOT_START) 0.01 · Lot_multiplier (GRIDH_LOT_MULT) 1.0 ·
  Take_profit_combined_pips (GRIDH_TP_PIPS) 420 · Pip_step_in_pips (GRIDH_STEP_PIPS) 1020 ·
  Max_orders (GRIDH_MAX_ORDERS) 10 · Pip value (GRIDH_PIP_VALUE) 0.001
  Direction: GRIDH_DIR_MODE auto|buy|sell · GRIDH_SIGNAL_TF · GRIDH_EMA_PERIOD · GRIDH_SWING_STRENGTH
  Bound it: GRIDH_BASKET_STOP (<0, 0=off) · GRIDH_START_HOUR/FLAT_HOUR PKT window.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class GridHunter(GridBasketScalp):
    key = "grid_hunter"
    name = "Grid Hunter (one-way — DEMO ONLY)"
    max_trades = 500
    burst_open = 0
    base_lot = None
    basket_stop = -1e9
    manages_own_grid = True    # engine: exempt from the BASKET_BURST open-burst + add-cap
    description = ("ACCOUNT-KILLER replica of Gold Hunter V9 (re-decoded from 3954 live trades: "
                  "ONE direction, never hedged). Picks the side on a previous swing high/low "
                  "breakout confirmed by an EMA, then spams that one side with a tiny take-profit "
                  "and no stop. Banks on a trend that keeps running; blows up on a reversal. "
                  "DEMO/STUDY ONLY — never real money.")

    # ---- EA-named inputs ----
    def _lot_start(self):  return abs(float(getattr(self.config, "GRIDH_LOT_START", 0.01) or 0.01))
    def _lot_mult(self):   return max(1.0, float(getattr(self.config, "GRIDH_LOT_MULT", 1.0) or 1.0))
    def _tp_pips(self):    return abs(float(getattr(self.config, "GRIDH_TP_PIPS", 420) or 420))
    def _step_pips(self):  return abs(float(getattr(self.config, "GRIDH_STEP_PIPS", 1020) or 1020))
    def _maxord(self):     return max(1, int(getattr(self.config, "GRIDH_MAX_ORDERS", 10) or 10))
    def _pipv(self):       return abs(float(getattr(self.config, "GRIDH_PIP_VALUE", 0.001) or 0.001))
    # behavior mode (defaults match the REAL EA decoded from live trades)
    def _spam(self):       return bool(getattr(self.config, "GRIDH_SPAM", True))        # add every tick (ignore step)
    def _per_leg_tp(self): return bool(getattr(self.config, "GRIDH_PER_LEG_TP", False)) # close each leg at its own small TP
    # one-directional side pick
    def _dir_mode(self):   return str(getattr(self.config, "GRIDH_DIR_MODE", "auto") or "auto").lower()
    def _sig_tf(self):     return str(getattr(self.config, "GRIDH_SIGNAL_TF", "M5") or "M5")
    def _ema_period(self): return max(2, int(getattr(self.config, "GRIDH_EMA_PERIOD", 50) or 50))
    def _swing_str(self):  return max(1, int(getattr(self.config, "GRIDH_SWING_STRENGTH", 2) or 2))
    def _swing_look(self): return max(20, int(getattr(self.config, "GRIDH_SWING_LOOKBACK", 90) or 90))
    # bounding knobs
    def _side_stop(self):  return float(getattr(self.config, "GRIDH_BASKET_STOP", 0) or 0)
    def _start_hour(self): return int(getattr(self.config, "GRIDH_START_HOUR", 0))
    def _flat_hour(self):  return int(getattr(self.config, "GRIDH_FLAT_HOUR", 24))

    def _step(self):  return self._step_pips() * self._pipv()           # price distance between legs
    def _tp(self):    return self._tp_pips() * self._pipv()             # $ take-profit (0.01 lot)
    def _leg_lot(self, n):                                              # martingale lot for the n-th leg
        return round(self._lot_start() * (self._lot_mult() ** max(0, n - 1)), 2)

    def _in_window(self, now):
        s = self._start_hour(); e = self._flat_hour()
        if (s <= 0 and e >= 24) or now is None:
            return True
        ph = ((int(now) // 3600) + 5) % 24
        return s <= ph < e

    @staticmethod
    def _prev_swing(bars, strength):
        """Most-recent CONFIRMED fractal swing high and swing low from a list of OHLC
        bars (oldest->newest). A swing high at i = bars[i].high is the max of the
        `strength` bars on each side; swing low = the min. Scans newest->oldest and
        returns the first (nearest-in-time) of each. (None, None) if not enough data."""
        s = max(1, int(strength))
        n = len(bars)
        hi = lo = None
        for i in range(n - 1 - s, s - 1, -1):           # only pivots with s bars after them are confirmed
            if hi is None:
                h = bars[i]["high"]
                if all(h >= bars[i + k]["high"] for k in range(-s, s + 1) if k):
                    hi = h
            if lo is None:
                l = bars[i]["low"]
                if all(l <= bars[i + k]["low"] for k in range(-s, s + 1) if k):
                    lo = l
            if hi is not None and lo is not None:
                break
        return hi, lo

    def _pick_side(self, ctx):
        """The ONE direction to commit to when flat: 'BUY' | 'SELL' | None.
        Manual dashboard trend override wins; then GRIDH_DIR_MODE buy/sell forces a side;
        AUTO = previous swing high/low breakout confirmed by the EMA trend (the decoded EA)."""
        ov = getattr(ctx, "trend_override", None)
        if ov in ("BUY", "SELL"):
            return ov
        mode = self._dir_mode()
        if mode == "buy":
            return "BUY"
        if mode == "sell":
            return "SELL"
        # AUTO
        tf = self._sig_tf(); s = self._swing_str()
        bars = ctx.bars_at(tf, self._swing_look() + 2 * s + 5)
        if not bars or len(bars) < 2 * s + 3:
            return None
        psh, psl = self._prev_swing(bars, s)
        ema = ctx.ema_at(self._ema_period(), tf)
        if psh is None or psl is None or ema is None:
            return None
        price = ctx.mid
        if price > psh and price > ema:            # broke the prior swing high, in an uptrend
            return "BUY"
        if price < psl and price < ema:            # broke the prior swing low, in a downtrend
            return "SELL"
        return None                                 # no clean breakout -> stay flat

    def signal(self, ctx):
        """Dashboard trend display: the side currently held, or the side AUTO would commit."""
        if ctx.positions:
            return "BUY" if getattr(ctx.positions[0], "type", 0) == 0 else "SELL"
        return self._pick_side(ctx)

    def evaluate(self, ctx):
        now = getattr(getattr(ctx, "tick", None), "time", None)
        if not self._in_window(now):
            if ctx.count:
                return Decision.close("session end")
            return Decision.hold("outside session window")

        positions = ctx.positions
        tp = self._tp(); step = self._step(); mx = self._maxord(); sstop = self._side_stop()
        side = None
        if positions:
            side = "BUY" if getattr(positions[0], "type", 0) == 0 else "SELL"

        # 1) TAKE-PROFIT. Per-leg = bank the most-profitable leg; combined = close the
        #    whole (single-side) stack when its total hits the target.
        if positions:
            if self._per_leg_tp():
                winners = [p for p in positions if p.profit >= tp]
                if winners:
                    best = max(winners, key=lambda p: p.profit)
                    return Decision.close_many([best.ticket])
            else:
                if sum(p.profit for p in positions) >= tp:
                    return Decision.close_many([p.ticket for p in positions])
            # 1b) OPTIONAL combined stop on the one side (off by default)
            if sstop < 0 and sum(p.profit for p in positions) <= sstop:
                return Decision.close_many([p.ticket for p in positions])

        # 2) FLAT -> commit ONE direction (never a straddle). HOLD until there's a breakout.
        if not positions:
            pick = self._pick_side(ctx)
            if pick is None:
                return Decision.hold("waiting: no swing breakout")
            return Decision.open(pick, self._leg_lot(1))

        # 3) ADD legs — SAME committed side only (never hedge). SPAM = every tick up to
        #    Max_orders; STEP = only after a Pip_step adverse move from the worst leg.
        n = len(positions)
        if n < mx:
            spam = self._spam()
            if side == "BUY":
                if spam or ctx.ask <= min(p.price_open for p in positions) - step:
                    return Decision.add("BUY", self._leg_lot(n + 1))
            else:
                if spam or ctx.bid >= max(p.price_open for p in positions) + step:
                    return Decision.add("SELL", self._leg_lot(n + 1))
        return Decision.hold(f"{side} grid running ({n}/{mx})")

    def params(self):
        win = (f"{self._start_hour():02d}:00-{self._flat_hour():02d}:00 PKT"
               if not (self._start_hour() <= 0 and self._flat_hour() >= 24) else "all hours")
        mode = self._dir_mode()
        direction = ("AUTO: prev swing H/L breakout + "
                     f"EMA{self._ema_period()} on {self._sig_tf()} (strength {self._swing_str()})"
                     if mode == "auto" else f"FORCED {mode.upper()} only")
        return {
            "MODE": "one-directional averaging grid (Gold Hunter V9 re-decode: never hedges)",
            "DIRECTION": direction,
            "LOT": f"{self._lot_start()} x{self._lot_mult():g}/leg" if self._lot_mult() > 1 else self._lot_start(),
            "ADD": "SPAM every tick" if self._spam() else f"on {self._step_pips():g}pip (${self._step():.2f}) adverse move",
            "TAKE_PROFIT": (f"{self._tp_pips():g} pips = ${self._tp():.2f} "
                            + ("per leg" if self._per_leg_tp() else "combined on the side")),
            "MAX_ORDERS": f"{self._maxord()} (one side)",
            "SIDE_STOP": (f"-${abs(self._side_stop()):.0f}" if self._side_stop() < 0 else "OFF (unbounded)"),
            "SESSION": win,
            "SAFETY": "ACCOUNT-KILLER — demo/DRY-RUN only; banks on a trend, blows up on a reversal",
        }
