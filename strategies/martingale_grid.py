"""
Strategy — "Martingale Grid (news)"

The aggressive social-clip martingale, built to order: start at 0.01, add a BIGGER
leg every time price runs `MG_GRID_STEP` against the open basket, and close the
WHOLE basket on a take-profit that SCALES with the basket's total lots — so the
deeper the stack, the bigger the $ it banks on a small retrace. This is the exact
shape of the "power of robot" clips.

PROGRESSION (config.MG_PROGRESSION — dashboard-selectable)
  "x2"     geometric ×2   : 0.01, 0.02, 0.04, 0.08, 0.16, 0.32   (video-exact; max risk)
  "x1.5"   geometric ×1.5 : 0.01, 0.02, 0.03, 0.04, 0.06, 0.09   (floored monotonic)
  "linear" additive +base : 0.01, 0.02, 0.03, 0.04, 0.05, 0.06   (mildest)
  (base = config.LOT, so "start at 0.01" is just LOT = 0.01.)

TAKE-PROFIT — scaled by lots (resolves the "both legs AND lots grow" problem)
  One knob, config.MG_BASE_PROFIT ($ you'd take on a lone 0.01 leg). The live target
  is  MG_BASE_PROFIT × (total_lots / base) , so it rises automatically with the stack:
      1 leg  (0.01 lots) -> $1      3 legs (0.07 lots) -> $7
      5 legs (0.31 lots) -> $31     6 legs (0.63 lots) -> $63      (×2, base_profit $1)
  Because each added (bigger, worse-priced) leg drags the weighted-average entry toward
  price, a SMALL retrace past the average closes the whole basket green. That is the
  martingale "magic" — and the trap.

CAPS / SAFETY
  - MG_MAX_LEGS (default 6) is the HARD leg cap — the only automatic brake by default.
  - MG_BASKET_STOP is an OPTIONAL hard $ floor; 0 = OFF (default, by request). With it
    OFF, a one-way move (a real news trend, no retrace) stacks the growing lots into a
    deepening float with NO auto-exit — at ×2/6 legs that is 0.63 lots, i.e. a $10
    adverse move = −$630 floating. This is DEMO-only, blow-up-prone by design.
  - The dashboard basket-stop control still works on top of this if you switch it on.

TREND / SIDE
  Plain Grid-Basket-Scalp trend setter: price vs a 30-min MA, cross-only (trend_ma_period
  = 6 on M5). A manual TREND BUY/SELL from the dashboard overrides it (you pick the side,
  e.g. just before a news release). No ADX gate (adx_min = 0) — it fires freely.

NEWS NOTE
  Intended for news-breakout testing, which is the HARSHEST environment for a martingale
  (spreads blow out $0.24 -> $2–5, price can gap through several grid levels in one tick,
  and news trends one-way without the retrace the exit needs). Size tiny; this is a test.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class MartingaleGrid(GridBasketScalp):
    key = "martingale_grid"
    name = "Martingale Grid (news)"
    adx_min = 0              # fire freely; no trend-strength gate (news)
    description = ("Clip-style martingale: start 0.01, add a BIGGER leg every "
                   "MG_GRID_STEP against the basket (×2 / ×1.5 / linear, selectable), "
                   "close on a take-profit that SCALES with total lots. Max legs cap; "
                   "basket stop OFF by default. Blow-up-prone — demo only.")

    # Plain grid-basket trend setter (30-min MA, cross-only); manual override wins.
    trend_ma_period = 6
    base_lot = None          # None -> config.LOT (0.01 start)
    profit_target = None     # unused: the scaled TP below replaces the flat $ target
    basket_stop = None       # unused: optional MG_BASKET_STOP is read in evaluate()
    burst_open = 1           # one leg at a time — adds come on adverse moves, not a burst
    confirm_checks = 1       # open leg 1 immediately — no trend-steadiness wait (max churn)
    new_basket_delay = 0.0   # NO cool-down after a basket closes — re-open immediately
                             # (the engine prefers this over config.NEW_BASKET_DELAY_SEC)

    # ---- config-driven knobs (dashboard-editable, read live) ----
    @property
    def progression(self):
        return str(getattr(self.config, "MG_PROGRESSION", "x2")).strip().lower()

    @property
    def grid_step(self):
        return float(getattr(self.config, "MG_GRID_STEP", 1.0) or 1.0)

    @property
    def max_trades(self):
        return int(getattr(self.config, "MG_MAX_LEGS", 6) or 6)

    def lot_for(self, trade_index):
        """Lot for the (1-based) trade_index-th leg, per the selected progression."""
        base = self._p("base_lot", "LOT")
        n = max(1, int(trade_index))
        mode = self.progression
        if mode in ("x2", "2", "geometric2"):
            lot = base * (2.0 ** (n - 1))
        elif mode in ("x1.5", "1.5", "geometric1.5"):
            # Pure ×1.5 collides when rounded to 0.01 at micro-lots (leg 2 wouldn't
            # grow), so build it iteratively with a +base floor -> always monotonic:
            # 0.01, 0.02, 0.03, 0.04, 0.06, 0.09, ...
            lot = base
            for _ in range(n - 1):
                lot = max(round(lot * 1.5, 2), round(lot + base, 2))
            return max(0.01, round(lot, 2))
        else:                                   # "linear": +base each leg -> n*base
            lot = base * n
        return max(0.01, round(lot, 2))

    def _di_filter_blocks(self, ctx):
        """Optional DI chop filter (MG_DI_FILTER, default OFF). When ON, only OPEN a
        new basket while the DMI DI lines are TANGLED (|DI+ - DI-| < MG_DI_THRESH =
        no clear trend = ranging), since the martingale only survives in chop. Returns
        True to BLOCK the open. Default off -> never blocks (current behaviour)."""
        if not bool(getattr(self.config, "MG_DI_FILTER", False)):
            return False
        thresh = float(getattr(self.config, "MG_DI_THRESH", 12.0) or 12.0)
        dip, dim, gap, _gp = self._dmi(ctx, self.adx_tf, 14)
        if dip is None:
            return True                       # not enough data yet -> don't open
        return abs(gap) >= thresh             # lines spread = trending -> block

    def evaluate(self, ctx):
        """Adverse-move martingale grid with a lot-scaled take-profit.

        1) EXIT the whole basket on the scaled target (or the optional hard stop).
        2) FLAT -> confirm the trend, open leg 1.
        3) OPEN -> add a bigger leg each time price moves MG_GRID_STEP against the
           worst entry, up to MG_MAX_LEGS. No trend-flip exit (held to target)."""
        base = self._p("base_lot", "LOT")
        grid = self.grid_step
        max_legs = self.max_trades
        base_profit = float(getattr(self.config, "MG_BASE_PROFIT", 1.0) or 1.0)
        stop = float(getattr(self.config, "MG_BASKET_STOP", 0.0) or 0.0)   # 0 = OFF

        # total lots actually open (robust to partial/under-fills), and the scaled target
        total_lots = sum(float(getattr(p, "volume", 0.0) or 0.0) for p in ctx.positions)
        tp = base_profit * (total_lots / base) if (ctx.count and base > 0) else base_profit

        # 1) EXITS first — scaled target, then the OPTIONAL hard $ stop.
        if ctx.count:
            if ctx.pnl >= tp:
                return Decision.close("target")
            if stop < 0 and ctx.pnl <= stop:
                return Decision.close("stop")

        # 2) FLAT -> confirm the trend is steady, then open leg 1.
        if ctx.count == 0:
            direction = self.signal(ctx)
            if direction is None:
                self._confirm_dir = None
                self._confirm_n = 0
                return Decision.hold("waiting for a trend")
            if self._confirm_dir == direction:
                self._confirm_n += 1
            else:
                self._confirm_dir = direction
                self._confirm_n = 1
            need = max(1, int(getattr(self, "confirm_checks", 1) or 1))
            if self._confirm_n < need:
                return Decision.hold(f"confirming {direction} {self._confirm_n}/{need}")
            if self._di_filter_blocks(ctx):
                return Decision.hold("DI filter: not choppy (lines spread)")
            return Decision.open(direction, self.lot_for(1))

        # 3) BASKET OPEN -> add a bigger leg on a MG_GRID_STEP adverse move.
        self._confirm_dir = None
        self._confirm_n = 0
        direction = ctx.direction
        if ctx.count < max_legs:
            anchor = ctx.worst_entry(direction)
            if anchor is not None:
                adverse = ((direction == "BUY" and ctx.mid <= anchor - grid) or
                           (direction == "SELL" and ctx.mid >= anchor + grid))
                if adverse:
                    return Decision.add(direction, self.lot_for(ctx.count + 1))

        tail = "" if stop < 0 else "  (no stop)"
        return Decision.hold(
            f"{ctx.count} legs, {total_lots:.2f} lots -> target ${tp:.0f}{tail}")

    def params(self):
        """Dashboard display of the effective knobs for this strategy."""
        p = super().params()
        base = self._p("base_lot", "LOT")
        p["LOT"] = f"{base} {self.progression}"
        p["GRID_STEP"] = self.grid_step
        p["MAX_TRADES"] = self.max_trades
        p["PROFIT_TARGET"] = f"${float(getattr(self.config, 'MG_BASE_PROFIT', 1.0)):.2g}×lots"
        stop = float(getattr(self.config, "MG_BASKET_STOP", 0.0) or 0.0)
        p["BASKET_STOP"] = stop if stop < 0 else "off"
        if bool(getattr(self.config, "MG_DI_FILTER", False)):
            p["DI_FILTER"] = f"chop-only |gap|<{float(getattr(self.config,'MG_DI_THRESH',12.0)):.0f}"
        else:
            p["DI_FILTER"] = "off"
        return p
