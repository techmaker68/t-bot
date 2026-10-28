"""
Strategy — "Grid Basket Scalp — Layered + Structure (HH/HL)"

Built ON TOP of the Layered Recovery strategy (park-at-loss + recovery scalps):
everything about the basket, parking, recovery, trailing and persistence is
inherited UNCHANGED. The ONE addition is a MARKET-STRUCTURE check in the trend
decision — the thing no other strategy of ours does.

THE STRUCTURE CHECK (public price-action logic, clean-room)
  A new basket's direction must be confirmed by swing structure, not just the
  moving average:
    * UPTREND  = the last two swing HIGHS are rising (higher highs) AND the last
                 two swing LOWS are rising (higher lows)      -> BUY allowed
    * DOWNTREND = lower highs AND lower lows                   -> SELL allowed
  Swing points are found with a simple fractal (a bar whose high/low is the
  extreme of `swing_k` bars on each side). A pivot only counts once `swing_k`
  bars have formed after it, so there is NO repaint / look-ahead.

HOW THE TREND DECISION COMBINES
  A basket opens only when the inherited MA trend AND the HH/HL structure agree on
  the same direction. If structure is unclear (not a clean HH/HL or LH/LL) or
  disagrees with the MA, the strategy stays flat. This should mean FEWER baskets,
  opened only when price is genuinely trending by structure — attacking the cause
  of stuck baskets (opening into a non-trend).

Everything else is inherited from GridBasketScalpLayered and isolated to this key;
no other strategy is affected. Demo only, fixed 0.01 lot.

CONFIG (class attrs)
  swing_k (fractal strength), structure_lookback (bars scanned), structure_tf,
  plus all inherited layered knobs (recovery_trigger, recovery_legs, trail_*,
  basket_stop, max_trades, profit_target).
"""

from .grid_basket_scalp_layered import GridBasketScalpLayered


class GridBasketScalpStructure(GridBasketScalpLayered):
    key = "grid_basket_scalp_structure"
    name = "Grid Basket Scalp — Layered + Structure (HH/HL)"
    description = ("Layered Recovery, but a basket opens only when the MA trend AND "
                  "market structure agree — higher highs + higher lows for BUY, lower "
                  "highs + lower lows for SELL (fractal swing points, no repaint). "
                  "Fewer, structure-confirmed baskets. Demo only.")

    # --- Market-structure (swing) settings ---
    swing_k = 2                 # fractal strength: bars required each side of a pivot
    structure_lookback = 120    # bars scanned for swing points (M5: ~10h)
    structure_tf = None         # None -> config.TIMEFRAME

    # ---------------------------------------------------------------- structure
    def _structure_dir(self, ctx):
        """'BUY'/'SELL'/None from swing structure: HH+HL = up, LH+LL = down. Uses
        completed candles only; a pivot needs `swing_k` bars after it to confirm, so
        no look-ahead. None if structure is unclear / not enough history."""
        tf = getattr(self, "structure_tf", None) or self.config.TIMEFRAME
        k = max(1, int(self.swing_k))
        bars = ctx.bars_at(tf, int(self.structure_lookback))
        if not bars or len(bars) < 4 * k + 6:
            return None
        highs = [b["high"] for b in bars]
        lows = [b["low"] for b in bars]
        n = len(bars)
        swing_highs = []
        swing_lows = []
        # A confirmed pivot sits at index i with k bars on each side (i up to n-k-1).
        for i in range(k, n - k):
            if (all(highs[i] > highs[i - j] for j in range(1, k + 1)) and
                    all(highs[i] >= highs[i + j] for j in range(1, k + 1))):
                swing_highs.append(highs[i])
            if (all(lows[i] < lows[i - j] for j in range(1, k + 1)) and
                    all(lows[i] <= lows[i + j] for j in range(1, k + 1))):
                swing_lows.append(lows[i])
        if len(swing_highs) < 2 or len(swing_lows) < 2:
            return None
        h_new, h_prev = swing_highs[-1], swing_highs[-2]
        l_new, l_prev = swing_lows[-1], swing_lows[-2]
        if h_new > h_prev and l_new > l_prev:       # higher highs + higher lows
            return "BUY"
        if h_new < h_prev and l_new < l_prev:       # lower highs + lower lows
            return "SELL"
        return None                                  # mixed / no clean structure

    # ---------------------------------------------------------------- the brain
    def signal(self, ctx):
        """Open-direction: the inherited MA trend AND the HH/HL structure must agree.
        Else None (stay flat)."""
        override = getattr(ctx, "trend_override", None)
        if override in ("BUY", "SELL"):
            return override                          # manual dashboard override wins
        ma_dir = super().signal(ctx)                 # inherited MA-based trend
        if ma_dir is None:
            return None
        st_dir = self._structure_dir(ctx)            # HH/HL structure
        if st_dir is None or st_dir != ma_dir:
            return None                              # require BOTH to agree
        return ma_dir
