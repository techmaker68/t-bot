"""
Strategy — "Grid Basket Scalp — Layered Recovery + Premium/Discount"

Exactly the layered-recovery strategy (park a stuck basket + scalp a separate
same-direction recovery sub-basket), PLUS two extra ENTRY gates aimed squarely at
reducing STUCK baskets:

  PREMIUM / DISCOUNT (SMC)  — only SHORT in the upper half of the recent swing
    range (premium), only BUY in the lower half (discount). Refuses the
    "short the low / buy the high" entries that get stuck at an extreme.

  TRIPLE-EMA RIBBON REGIME FILTER — only open WITH an established trend: the
    25/50/100 EMA must be STACKED in order and all SLOPING the same way as the
    trade (optionally also SEPARATED, not tangled). Refuses entries while the
    market is sideways or the EMAs are crossing — the "AVOID" regime.

THE IDEA
  A stuck basket is almost always one opened at an EXTREME that then reverses, or
  opened in chop that never trends. Premium/Discount catches the first; the ribbon
  catches the second. Together they approximate a PULLBACK-WITH-TREND entry:
    * SELL only when the ribbon points DOWN and price is in the PREMIUM (a bounce
      in a downtrend), and
    * BUY only when the ribbon points UP and price is in the DISCOUNT (a dip in an
      uptrend).

Both gates sit ON TOP of the inherited support/room + RSI guards (this overrides
_guard_block to chain: support/RSI -> ribbon -> premium/discount), so they also
apply to manual recovery bursts. Everything else — parking, recovery, caps,
catastrophe stop, restart-safe state, the daily P&L limit — is inherited unchanged.
Demo-test first; expect BOTH gates together to cut trade count a lot.

Tune via the class attrs. Set require_pd / require_ribbon = False to disable either
gate independently (both off = plain layered recovery).
"""

from .grid_basket_scalp_layered import GridBasketScalpLayered


class GridBasketScalpLayeredPD(GridBasketScalpLayered):
    key = "grid_basket_scalp_layered_pd"
    name = "Grid Basket Scalp — Layered + Premium/Discount"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.97->1.12 PF, 3/4 quarters)
    description = ("Layered recovery with two extra entry gates: Premium/Discount "
                  "(SMC — short only in the upper half of the recent range, buy only "
                  "in the lower half) AND a 25/50/100-EMA ribbon regime filter (trade "
                  "only with a stacked, same-sloping ribbon; skip sideways/crossing). "
                  "Aims to cut stuck baskets. Inherits support/RSI guards, recovery, "
                  "caps, catastrophe stop, daily limits. Demo only.")

    # --- PREMIUM / DISCOUNT GATE ---
    require_pd = False     # OFF for now: testing RIBBON-ONLY first (bigger sample, it's
                           # the filter doing the real work). Flip True to re-add PD.
    pd_tf = None           # None = use the STRATEGY's own timeframe (config.TIMEFRAME,
                           # e.g. M5) so the range matches what the trend reacts to;
                           # set e.g. "M15" to override with a fixed timeframe.
    pd_lookback = 20       # bars used to define the range high/low (20 x M5 = ~1.7h)
    pd_threshold = 0.5     # 0.5 = equilibrium split; higher = stricter
                           # (0.6 -> short only in the top 40%, buy only in bottom 40%)

    # --- TRIPLE-EMA RIBBON REGIME FILTER ---
    require_ribbon = True
    ribbon_tf = None           # None = use config.TIMEFRAME (M5), match PD + strategy;
                               # set e.g. "M15" to override with a fixed timeframe.
    ribbon_fast = 25           # fast / mid / slow EMA periods (the 25/50/100 ribbon)
    ribbon_mid = 50
    ribbon_slow = 100
    ribbon_slope_bars = 3      # each EMA must have moved the trade's way over this many
                               # bars (slope check) -> excludes flat/sideways ribbons
    ribbon_min_sep_atr = 0.0   # OPTIONAL separation: each adjacent EMA gap must be at
                               # least this * ATR(ribbon_atr_period) on ribbon_tf. 0 =
                               # off (alignment + slope only). ~0.3-0.5 = "not tangled".
    ribbon_atr_period = 14

    def _pd_block(self, ctx, direction):
        """(blocked, why): block a SELL taken in DISCOUNT (lower half of the range)
        and a BUY taken in PREMIUM (upper half). require_pd=False or no data -> allow."""
        if not getattr(self, "require_pd", False):
            return False, ""
        tf = getattr(self, "pd_tf", None) or self.config.TIMEFRAME   # match the strategy's TF
        bars = ctx.bars_at(tf, self.pd_lookback)
        if not bars or len(bars) < 2:
            return False, ""
        hi = max(b["high"] for b in bars)
        lo = min(b["low"] for b in bars)
        if hi <= lo:
            return False, ""
        pos = (ctx.mid - lo) / (hi - lo)          # 0 = at the low, 1 = at the high
        thr = float(self.pd_threshold)
        if direction == "SELL" and pos < thr:
            return True, f"discount {pos:.0%} (short needs premium >= {thr:.0%})"
        if direction == "BUY" and pos > (1 - thr):
            return True, f"premium {pos:.0%} (buy needs discount <= {1 - thr:.0%})"
        return False, ""

    def _ribbon_block(self, ctx, direction):
        """(blocked, why): only allow an entry WITH the trend the 25/50/100 ribbon
        shows. Block unless the three EMAs are STACKED in order for `direction` and all
        SLOPING that way (and, if ribbon_min_sep_atr>0, SEPARATED by >= that*ATR). Any
        missing data -> allow (treat as 'not ready', don't block)."""
        if not getattr(self, "require_ribbon", False):
            return False, ""
        tf = getattr(self, "ribbon_tf", None) or self.config.TIMEFRAME   # match strategy TF
        f = ctx.ema_at(self.ribbon_fast, tf)
        m = ctx.ema_at(self.ribbon_mid, tf)
        s = ctx.ema_at(self.ribbon_slow, tf)
        if f is None or m is None or s is None:
            return False, ""                       # not enough data -> don't block
        sb = int(self.ribbon_slope_bars)
        fp = ctx.ema_at(self.ribbon_fast, tf, sb)
        mp = ctx.ema_at(self.ribbon_mid, tf, sb)
        sp = ctx.ema_at(self.ribbon_slow, tf, sb)
        if fp is None or mp is None or sp is None:
            return False, ""

        if direction == "BUY":
            stacked = f > m > s                     # 25 above 50 above 100
            sloping = f > fp and m > mp and s > sp  # all three rising
            word = "up"
        else:                                       # SELL
            stacked = f < m < s                     # 25 below 50 below 100
            sloping = f < fp and m < mp and s < sp  # all three falling
            word = "down"

        if not stacked:
            return True, f"ribbon not stacked {word} (25/50/100 {f:.2f}/{m:.2f}/{s:.2f})"
        if not sloping:
            return True, f"ribbon not sloping {word} (sideways/turning)"

        sep = float(getattr(self, "ribbon_min_sep_atr", 0.0) or 0.0)
        if sep > 0:
            atr = ctx.atr_at(self.ribbon_atr_period, tf)
            if atr:
                need = sep * atr
                if abs(f - m) < need or abs(m - s) < need:
                    return True, (f"ribbon tangled (gaps "
                                  f"${abs(f - m):.2f}/${abs(m - s):.2f} "
                                  f"< ${need:.2f})")
        return False, ""

    def _guard_block(self, ctx, direction):
        """Chain the inherited support/room + RSI guards, THEN the ribbon regime filter,
        THEN the premium/discount gate. Used for both the first-basket open and manual
        recovery bursts. First reason that blocks wins."""
        blocked, why = super()._guard_block(ctx, direction)   # support/room + RSI
        if blocked:
            return True, why
        blocked, why = self._ribbon_block(ctx, direction)     # trend regime
        if blocked:
            return True, why
        return self._pd_block(ctx, direction)                 # + premium/discount
