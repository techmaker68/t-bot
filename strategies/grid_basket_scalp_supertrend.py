"""
Strategy — "Grid Basket Scalp — Supertrend Trend"

A clean-room basket scalper whose ENTRY BRAIN is a 3-factor trend confirmation
(Supertrend + EMA stack + RSI), built from public indicator logic — NOT decompiled
from any product. It reuses the exact basket-scalp machinery of GridBasketScalp
(burst-stack same-side 0.01 lots, close the WHOLE basket at a small +$ target,
hard catastrophe basket_stop) and changes ONLY *when* a basket is allowed to open.

WHY THIS ONE IS DIFFERENT
  The plain GridBasketScalp opens a basket on a single fast-MA cross — so it fires
  in chop and right into reversals, which is how baskets get stuck. This one only
  opens a basket when THREE things agree on the same direction:
    1. SUPERTREND (ATR bands) says the trend is up/down,
    2. the EMA stack (fast > slow for up, fast < slow for down) agrees,
    3. RSI is NOT already at the chasing extreme (don't buy an overbought top /
       sell an oversold bottom).
  The goal is FEWER, better-aligned baskets that are more likely to see a small
  continuation tick into the +$ target — i.e. fewer stuck baskets — rather than a
  cleverer way to rescue one after it's stuck.

WHAT IS UNCHANGED (inherited, isolated to this key)
  Burst-stack open, grid top-up to max_trades, close the whole basket at
  +profit_target, FIXED 0.01 lots (no martingale), and the hard basket_stop
  catastrophe cap. The engine's DAILY profit/loss gate still stops the instance at
  the daily goal exactly as for every other strategy — nothing here touches it.

HONEST NOTE
  A better entry filter reduces how often a basket gets stuck; it does NOT create
  an edge where the underlying scalp has none. On gold the basket's floating-
  drawdown risk is still real, so the basket_stop is NOT optional. Demo only.

CONFIG (class attrs; tune from the Backtest tab / class)
  st_period, st_mult, ema_fast, ema_slow, rsi_period, rsi_ob, rsi_os, use_rsi,
  plus the inherited profit_target / max_trades / basket_stop / burst_open.
  Reads indicators on config.TIMEFRAME (M5 recommended).
"""

from .grid_basket_scalp import GridBasketScalp


class GridBasketScalpSupertrend(GridBasketScalp):
    key = "grid_basket_scalp_supertrend"
    name = "Grid Basket Scalp — Supertrend Trend"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.90->0.95, less bleed)
    description = ("Basket scalper that opens only when Supertrend + EMA stack + RSI "
                  "all agree on direction (fewer, trend-aligned baskets), then scalps "
                  "the whole basket out at a small +$ target with a hard catastrophe "
                  "stop. Clean-room Supertrend/EMA/RSI. Demo only.")

    # --- Entry brain (Supertrend + EMA + RSI) ---
    st_period = 10        # ATR length for Supertrend
    st_mult   = 3.0       # Supertrend band multiplier (smaller = more responsive)
    st_tf     = None      # None -> config.TIMEFRAME
    ema_fast  = 50        # fast EMA (trend)
    ema_slow  = 200       # slow EMA (trend)
    use_rsi   = True
    rsi_period = 14
    rsi_ob    = 70        # don't open BUY when RSI >= this (chasing a top)
    rsi_os    = 30        # don't open SELL when RSI <= this (chasing a bottom)

    # --- Basket scalp tuning (override GridBasketScalp defaults) ---
    profit_target = 2.0   # close the WHOLE basket at +$2 combined (small scalp)
    max_trades    = 6     # up to 6 same-side 0.01 legs
    burst_open    = 6     # open the batch in one cycle
    basket_stop   = -30.0 # hard catastrophe cap (NOT optional on gold)
    confirm_checks = 2    # trend already filtered -> fewer confirm ticks needed

    # ---------------------------------------------------------------- supertrend
    def _supertrend_dir(self, ctx):
        """'BUY'/'SELL'/None from a classic ATR-band Supertrend on the TF. Uses
        completed candles only (no repaint). None if not enough history."""
        tf = getattr(self, "st_tf", None) or self.config.TIMEFRAME
        period = int(self.st_period); mult = float(self.st_mult)
        bars = ctx.bars_at(tf, period + 80)
        if not bars or len(bars) < period + 5:
            return None
        highs = [b["high"] for b in bars]
        lows  = [b["low"] for b in bars]
        closes = [b["close"] for b in bars]
        n = len(bars)
        if n <= period:
            return None
        # True range + Wilder ATR (seeded at index `period`)
        tr = [0.0] * n
        for i in range(1, n):
            tr[i] = max(highs[i] - lows[i],
                        abs(highs[i] - closes[i - 1]),
                        abs(lows[i] - closes[i - 1]))
        atr = [None] * n
        atr[period] = sum(tr[1:period + 1]) / period
        for i in range(period + 1, n):
            atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period
        # Supertrend recursion
        fu = fl = None; trend = 0
        for i in range(period, n):
            hl2 = (highs[i] + lows[i]) / 2.0
            up = hl2 + mult * atr[i]
            lo = hl2 - mult * atr[i]
            if i == period:
                fu, fl = up, lo
                trend = 1 if closes[i] >= hl2 else -1
                continue
            fu = up if (up < fu or closes[i - 1] > fu) else fu
            fl = lo if (lo > fl or closes[i - 1] < fl) else fl
            if closes[i] > fu:
                trend = 1
            elif closes[i] < fl:
                trend = -1
            # else: carry previous trend
        return "BUY" if trend == 1 else ("SELL" if trend == -1 else None)

    # ---------------------------------------------------------------- the brain
    def signal(self, ctx):
        """Open-direction for a NEW basket: only when Supertrend AND the EMA stack
        agree, AND RSI is not at the chasing extreme. Else None (stay flat)."""
        override = getattr(ctx, "trend_override", None)
        if override in ("BUY", "SELL"):
            return override                      # manual dashboard override wins
        tf = self.config.TIMEFRAME
        st = self._supertrend_dir(ctx)
        if st is None:
            return None
        f = ctx.ema_at(self.ema_fast, tf)
        s = ctx.ema_at(self.ema_slow, tf)
        if f is None or s is None:
            return None
        ema_dir = "BUY" if f > s else "SELL"
        if st != ema_dir:
            return None                          # Supertrend & EMA must agree
        if self.use_rsi:
            r = ctx.rsi_at(self.rsi_period, tf)
            if r is not None:
                if st == "BUY" and r >= self.rsi_ob:
                    return None                  # don't chase an overbought top
                if st == "SELL" and r <= self.rsi_os:
                    return None                  # don't chase an oversold bottom
        return st
