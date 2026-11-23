"""
Strategy — "Grid Hunter (dual grid — DEMO ONLY)"

A behavioral replica of the "Gold Hunter V9 / Finance Scalper Bot V1" MT5 EA, calibrated
from 1,379 of its REAL live trades (pulled from the demo account). It is a dual-direction
fixed-lot averaging grid with a TINY combined take-profit, which is why it churns fast and
banks steadily in a range — and blows up on a trend.

!!! DANGER — ACCOUNT-KILLER. DEMO / DRY-RUN ONLY. !!!
  Real-trade decode: in a falling market it fired ~1,376 sells (each banking ~$0.1-0.4) while
  the buy side sat underwater; it hit "No money" (margin call) within 30s on earlier settings.
  Banks on chop, wipes the account (plus the deposit) on the first sustained trend. No stop.

INPUTS (named to match the EA so you can plug in the same values)
  Lot_start                 (GRIDH_LOT_START)   0.01
  Lot_multiplier            (GRIDH_LOT_MULT)    1.0   (>1 = martingale lot per leg)
  Take_profit_combined_pips (GRIDH_TP_PIPS)     420   (combined profit per side to close it)
  Pip_step_in_pips          (GRIDH_STEP_PIPS)   1020  (adverse move before adding a leg)
  Max_orders                (GRIDH_MAX_ORDERS)  10    (per side)
  Pip value (price/pip)     (GRIDH_PIP_VALUE)   0.001 (3-digit XAUUSDm; 420pip=$0.42, 1020=$1.02)

HOW IT TRADES (matches the EA)
  Straddle a BUY + SELL grid. Each side: add a 0.01 leg every Pip_step adverse move (buy side
  averages down, sell side up), up to Max_orders, NO stop. Close a side when its COMBINED
  profit reaches Take_profit_combined, then re-seed it. With pip=0.001 the TP is ~$0.42, so a
  side closes on the slightest favorable move -> fast churn (what you saw live).

KNOBS TO BOUND IT LATER (defaults = raw EA)
  GRIDH_BASKET_STOP (<0, 0=off) cut a side at this $ loss. GRIDH_START_HOUR/FLAT_HOUR PKT window.
  Bounding it removes the fake returns (PF ~0.7). Requires config.BASKET_BURST=0.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class GridHunter(GridBasketScalp):
    key = "grid_hunter"
    name = "Grid Hunter (dual grid — DEMO ONLY)"
    max_trades = 500
    burst_open = 0
    base_lot = None
    basket_stop = -1e9
    manages_own_grid = True    # engine: exempt from the BASKET_BURST open-burst + add-cap
    description = ("ACCOUNT-KILLER replica of Gold Hunter V9 / Finance Scalper Bot V1: dual "
                   "fixed-lot averaging grid with a tiny combined take-profit (fast churn), no "
                   "stop. Banks on chop, blows up on a trend. DEMO/STUDY ONLY — never real money.")

    # ---- EA-named inputs ----
    def _lot_start(self):  return abs(float(getattr(self.config, "GRIDH_LOT_START", 0.01) or 0.01))
    def _lot_mult(self):   return max(1.0, float(getattr(self.config, "GRIDH_LOT_MULT", 1.0) or 1.0))
    def _tp_pips(self):    return abs(float(getattr(self.config, "GRIDH_TP_PIPS", 420) or 420))
    def _step_pips(self):  return abs(float(getattr(self.config, "GRIDH_STEP_PIPS", 1020) or 1020))
    def _maxord(self):     return max(1, int(getattr(self.config, "GRIDH_MAX_ORDERS", 10) or 10))
    def _pipv(self):       return abs(float(getattr(self.config, "GRIDH_PIP_VALUE", 0.001) or 0.001))
    # behavior mode (defaults match the REAL EA decoded from live trades)
    def _spam(self):       return bool(getattr(self.config, "GRIDH_SPAM", True))        # add every tick (ignore step)
    def _per_leg_tp(self): return bool(getattr(self.config, "GRIDH_PER_LEG_TP", True))  # close each leg at its own small TP
    # bounding knobs
    def _side_stop(self):  return float(getattr(self.config, "GRIDH_BASKET_STOP", 0) or 0)
    def _start_hour(self): return int(getattr(self.config, "GRIDH_START_HOUR", 0))
    def _flat_hour(self):  return int(getattr(self.config, "GRIDH_FLAT_HOUR", 24))

    def _step(self):  return self._step_pips() * self._pipv()           # price distance between legs
    def _tp(self):    return self._tp_pips() * self._pipv()             # $ combined per side (0.01 lot)
    def _leg_lot(self, n):                                              # martingale lot for the n-th leg
        return round(self._lot_start() * (self._lot_mult() ** max(0, n - 1)), 2)

    def _in_window(self, now):
        s = self._start_hour(); e = self._flat_hour()
        if (s <= 0 and e >= 24) or now is None:
            return True
        ph = ((int(now) // 3600) + 5) % 24
        return s <= ph < e

    def evaluate(self, ctx):
        now = getattr(getattr(ctx, "tick", None), "time", None)
        if not self._in_window(now):
            if ctx.count:
                return Decision.close("session end")
            return Decision.hold("outside session window")

        buys  = [p for p in ctx.positions if getattr(p, "type", 0) == 0]
        sells = [p for p in ctx.positions if getattr(p, "type", 0) == 1]
        bp = sum(p.profit for p in buys)
        sp = sum(p.profit for p in sells)
        tp = self._tp(); step = self._step(); mx = self._maxord(); sstop = self._side_stop()

        # 1) TAKE-PROFIT. Real EA closes each leg at its OWN small profit (per-leg); 'combined'
        #    closes the whole side at a combined target.
        if self._per_leg_tp():
            winners = [p for p in ctx.positions if p.profit >= tp]
            if winners:
                best = max(winners, key=lambda p: p.profit)        # bank the most-profitable leg
                return Decision.close_many([best.ticket])
        else:
            if buys and bp >= tp:
                return Decision.close_many([p.ticket for p in buys])
            if sells and sp >= tp:
                return Decision.close_many([p.ticket for p in sells])
        # 1b) OPTIONAL per-side combined stop (off by default)
        if sstop < 0 and buys and bp <= sstop:
            return Decision.close_many([p.ticket for p in buys])
        if sstop < 0 and sells and sp <= sstop:
            return Decision.close_many([p.ticket for p in sells])

        # 2) seed the straddle
        if ctx.count == 0:
            return Decision.open("BUY", self._leg_lot(1))
        if not buys:
            return Decision.add("BUY", self._leg_lot(1))
        if not sells:
            return Decision.add("SELL", self._leg_lot(1))

        # 3) ADD legs. SPAM mode (default, = the real EA) adds up to Max_orders per side on
        #    EVERY tick, ignoring the step. Otherwise add only on a Pip_step adverse move.
        spam = self._spam()
        if len(buys) < mx and (spam or ctx.ask <= min(p.price_open for p in buys) - step):
            return Decision.add("BUY", self._leg_lot(len(buys) + 1))
        if len(sells) < mx and (spam or ctx.bid >= max(p.price_open for p in sells) + step):
            return Decision.add("SELL", self._leg_lot(len(sells) + 1))
        return Decision.hold("grid running")

    def params(self):
        win = (f"{self._start_hour():02d}:00-{self._flat_hour():02d}:00 PKT"
               if not (self._start_hour() <= 0 and self._flat_hour() >= 24) else "all hours")
        return {
            "MODE": "dual-direction averaging grid (Gold Hunter V9 replica)",
            "LOT": f"{self._lot_start()} x{self._lot_mult():g}/leg" if self._lot_mult() > 1 else self._lot_start(),
            "PIP_STEP": f"{self._step_pips():g} pips = ${self._step():.2f} adverse -> add a leg",
            "TAKE_PROFIT": f"{self._tp_pips():g} pips = ${self._tp():.2f} combined per side",
            "MAX_ORDERS": f"{self._maxord()} per side",
            "PER_SIDE_STOP": (f"-${abs(self._side_stop()):.0f}" if self._side_stop() < 0 else "OFF (unbounded)"),
            "SESSION": win,
            "SAFETY": "ACCOUNT-KILLER — demo/DRY-RUN only; banks on chop, blows up on a trend",
        }
