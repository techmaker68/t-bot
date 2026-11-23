"""
Strategy — "Grid Hunter (dual-direction grid)"

A faithful replica of the "Gold Hunter V9 / Finance Scalper Bot V1" MT5 EA — a dual-direction
fixed-lot averaging grid. Built so it can be studied and (later) bounded in THIS framework.

!!! DANGER — THIS IS AN ACCOUNT-KILLER. DEMO/STUDY ONLY. !!!
  It banks tiny capped wins by holding an UNBOUNDED averaged loser with NO stop. Tick-replay
  on real gold: a normal trending day margin-calls a $150 account (Aug 7 in <7h; Oct 6 in the
  Oct backtest). It "makes money" only until the first real trend, then gives back everything
  plus the deposit. The user's own live account shows 40+ stop-outs from this exact genus.
  Run it ONLY on demo / DRY-RUN, and ONLY to study it.

HOW IT WORKS (matches the EA)
  1. Open a 0.01 BUY and a 0.01 SELL (a straddle) — two independent baskets.
  2. GRID-ADD: every GRIDH_STEP ($10.2) the price moves AGAINST a basket, add 0.01 in that
     direction (buy basket averages DOWN, sell basket averages UP), up to GRIDH_MAX_ORDERS (99).
  3. TAKE-PROFIT: when a basket's COMBINED floating profit reaches +GRIDH_TP ($4.2), close that
     whole side and re-seed it. (Each side is closed independently via close_many.)
  Fixed 0.01 lot (no martingale). No stop, no time filter — exactly like the EA at default.

KNOBS FOR BOUNDING IT LATER (defaults = the raw EA)
  GRIDH_BASKET_STOP (<0, 0=off): cut a side when its combined loss hits this $ (adds a stop).
  GRIDH_START_HOUR / GRIDH_FLAT_HOUR (0/24 = off): PKT session window + force-flat.
  NOTE: in testing, every such bound REMOVES the fake returns and reveals PF ~0.7 — a grid's
  profit mechanism IS its risk mechanism. See xau-bot-findings. Requires config.BASKET_BURST=0.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class GridHunter(GridBasketScalp):
    key = "grid_hunter"
    name = "Grid Hunter (dual grid — DEMO ONLY)"
    max_trades = 99
    burst_open = 0
    base_lot = None            # None -> config.LOT (0.01)
    basket_stop = -1e9         # engine basket-stop off by default (manage our own optional stop)
    description = ("ACCOUNT-KILLER replica of the Gold Hunter V9 / Finance Scalper Bot V1 grid: "
                   "dual-direction fixed-lot averaging grid, +$4.2 per-side take-profit, $10.2 "
                   "step, up to 99 orders, NO stop. Blows up a small account on the first trend. "
                   "DEMO/STUDY ONLY — never real money.")

    def _step(self):      return abs(float(getattr(self.config, "GRIDH_STEP", 10.2) or 10.2))
    def _tp(self):        return abs(float(getattr(self.config, "GRIDH_TP", 4.2) or 4.2))
    def _maxord(self):    return max(1, int(getattr(self.config, "GRIDH_MAX_ORDERS", 99) or 99))
    def _side_stop(self): return float(getattr(self.config, "GRIDH_BASKET_STOP", 0) or 0)   # <0 = cut a side at this $ loss
    def _start_hour(self):return int(getattr(self.config, "GRIDH_START_HOUR", 0))
    def _flat_hour(self): return int(getattr(self.config, "GRIDH_FLAT_HOUR", 24))

    def _in_window(self, now):
        s = self._start_hour(); e = self._flat_hour()
        if s <= 0 and e >= 24 or now is None:
            return True
        ph = ((int(now) // 3600) + 5) % 24
        return s <= ph < e

    def evaluate(self, ctx):
        now = getattr(getattr(ctx, "tick", None), "time", None)
        # optional session window: outside it, force-flat everything
        if not self._in_window(now):
            if ctx.count:
                return Decision.close("session end")
            return Decision.hold("outside session window")

        buys  = [p for p in ctx.positions if getattr(p, "type", 0) == 0]
        sells = [p for p in ctx.positions if getattr(p, "type", 0) == 1]
        bp = sum(p.profit for p in buys)
        sp = sum(p.profit for p in sells)
        tp = self._tp(); step = self._step(); mx = self._maxord(); sstop = self._side_stop()

        # 1) take-profit: close a side whose COMBINED profit reached +TP
        if buys and bp >= tp:
            return Decision.close_many([p.ticket for p in buys])
        if sells and sp >= tp:
            return Decision.close_many([p.ticket for p in sells])
        # 1b) OPTIONAL per-side stop (off by default; the "bound it later" knob)
        if sstop < 0 and buys and bp <= sstop:
            return Decision.close_many([p.ticket for p in buys])
        if sstop < 0 and sells and sp <= sstop:
            return Decision.close_many([p.ticket for p in sells])

        # 2) seed the straddle (first position via OPEN, then the missing side via ADD)
        if ctx.count == 0:
            return Decision.open("BUY")
        if not buys:
            return Decision.add("BUY")
        if not sells:
            return Decision.add("SELL")

        # 3) grid-add on an adverse move of GRIDH_STEP
        if len(buys) < mx and ctx.ask <= min(p.price_open for p in buys) - step:
            return Decision.add("BUY")
        if len(sells) < mx and ctx.bid >= max(p.price_open for p in sells) + step:
            return Decision.add("SELL")
        return Decision.hold("grid running")

    def params(self):
        win = (f"{self._start_hour():02d}:00-{self._flat_hour():02d}:00 PKT"
               if not (self._start_hour() <= 0 and self._flat_hour() >= 24) else "all hours")
        return {
            "MODE": "dual-direction fixed-lot averaging grid (Gold Hunter V9 replica)",
            "GRID_STEP": f"${self._step():.2f} adverse move -> add a leg",
            "TAKE_PROFIT": f"${self._tp():.2f} combined per side -> close that side",
            "MAX_ORDERS": f"{self._maxord()} per side",
            "PER_SIDE_STOP": (f"cut a side at -${abs(self._side_stop()):.0f}" if self._side_stop() < 0 else "OFF (unbounded)"),
            "SESSION": win,
            "LOT": self.lot_for(1),
            "SAFETY": "ACCOUNT-KILLER — demo/DRY-RUN only; blows up on the first trend",
        }
