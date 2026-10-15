"""
strategies/entry_guards.py — shared ENTRY guards.

Two opt-in filters for NEW-basket entries, reconstructed from live data where
baskets opened at the bottom of the recent range reversed hard against us:

  SUPPORT / ROOM GUARD — don't SELL into a support zone or at a new low (mirror:
    don't BUY into resistance / at a new high). Skips when price is already
    at/through the recent range edge, or has too little price room to the nearest
    swing level.
  RSI EXHAUSTION FILTER — don't SELL when oversold (down-move exhausted, likely to
    bounce) or BUY when overbought.

Mix this in BEFORE the base Strategy in a subclass's bases, e.g.
    class Foo(EntryGuards, GridBasketScalp): ...
then set `require_room = True` / `use_rsi = True` to turn each on (both default OFF,
so mixing it in changes nothing until a strategy opts in). Call `_guard_block(ctx,
direction)` at the point of a would-be entry; it returns (blocked, why).

Needs the Context data helpers `bars_at` and `rsi_at` (present on the standard
Context); if the data source can't provide them the guards safely do not block.
"""


class EntryGuards:
    # --- SUPPORT / ROOM GUARD (off by default; opt in with require_room=True) ---
    require_room = False
    support_tf = "M15"          # timeframe for the support/resistance scan
    support_lookback = 16       # bars to scan (16 x M15 = ~4h)
    support_strength = 2        # swing pivot: low < this many bars on EACH side
    support_buffer = 2.0        # min price room ($) to support/resistance, else skip

    # --- RSI EXHAUSTION FILTER (off by default; opt in with use_rsi=True) ---
    use_rsi = False
    rsi_tf = "M5"
    rsi_period = 14
    rsi_oversold = 28.0         # skip SELL when RSI below this
    rsi_overbought = 72.0       # skip BUY  when RSI above this

    def _support_level(self, ctx, direction):
        """Nearest support BELOW price (for SELL) / resistance ABOVE (for BUY) in the
        recent support_tf window: the best swing pivot in that direction, else the
        range extreme. Returns (level, new_extreme). new_extreme = price is already
        at/through the range edge (a fresh low for SELL / high for BUY). (None, False)
        if there is not enough data (so the guard does not block)."""
        s = self.support_strength
        bars = ctx.bars_at(self.support_tf, self.support_lookback)
        if not bars or len(bars) < (2 * s + 1):
            return None, False
        price = ctx.mid
        if direction == "SELL":
            lows = [bars[i]["low"] for i in range(s, len(bars) - s)
                    if all(bars[i]["low"] <= bars[i + k]["low"]
                           for k in range(-s, s + 1) if k)]
            rng_low = min(b["low"] for b in bars)
            below = [lo for lo in lows if lo < price]
            return (max(below) if below else rng_low), (price <= rng_low)
        highs = [bars[i]["high"] for i in range(s, len(bars) - s)
                 if all(bars[i]["high"] >= bars[i + k]["high"]
                        for k in range(-s, s + 1) if k)]
        rng_high = max(b["high"] for b in bars)
        above = [hi for hi in highs if hi > price]
        return (min(above) if above else rng_high), (price >= rng_high)

    def _no_room(self, ctx, direction):
        """(blocked, why): block a SELL opened into support / at a new low (mirror for
        BUY). Too little price room to the nearest level, or already at the range edge."""
        if not getattr(self, "require_room", False):
            return False, ""
        level, new_extreme = self._support_level(ctx, direction)
        if level is None:
            return False, ""                       # no data -> don't block
        if new_extreme:
            return True, f"at a new {'low' if direction == 'SELL' else 'high'}"
        room = (ctx.mid - level) if direction == "SELL" else (level - ctx.mid)
        if room < self.support_buffer:
            lvl = "support" if direction == "SELL" else "resistance"
            return True, f"only ${room:.2f} to {lvl} {level:.2f} (need ${self.support_buffer:.2f})"
        return False, ""

    def _rsi_block(self, ctx, direction):
        """(blocked, why): block a SELL when oversold / a BUY when overbought (the move
        is exhausted against a fresh entry). None RSI -> don't block."""
        if not getattr(self, "use_rsi", False):
            return False, ""
        r = ctx.rsi_at(self.rsi_period, self.rsi_tf)
        if r is None:
            return False, ""
        if direction == "SELL" and r < self.rsi_oversold:
            return True, f"RSI {r:.0f} < {self.rsi_oversold:.0f} oversold"
        if direction == "BUY" and r > self.rsi_overbought:
            return True, f"RSI {r:.0f} > {self.rsi_overbought:.0f} overbought"
        return False, ""

    def _guard_block(self, ctx, direction):
        """Run both entry guards. Returns (blocked, why) — why is the first reason
        that blocks (support/room before RSI)."""
        blocked, why = self._no_room(ctx, direction)
        if blocked:
            return True, why
        return self._rsi_block(ctx, direction)
