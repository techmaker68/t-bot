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

    # --- SWING-ROOM GUARD (off by default; opt in with require_swing_room=True) ---
    # The ATR-scaled upgrade of the support/room guard: don't open a FADE basket right
    # at the adverse edge of the swing — a SELL hugging / through the nearest swing LOW
    # (selling the bottom), a BUY hugging / through the nearest swing HIGH (buying the
    # top). This is the #1 cause of stuck baskets (fade the WRONG extreme). Keeps fades
    # to the FAVORABLE side only (sell near highs, buy near lows). The buffer is
    # ATR-scaled (swing_room_atr * ATR) so it adapts to volatility — the fixed-$
    # support_buffer above is too tight for gold's ~$20 swings. Scans a FINER timeframe
    # than the M15 support guard so it tracks the swings you actually see on the chart.
    # NOTE: this is a RANGE/fade guard. In a real TREND price makes continuous new
    # extremes, so it would block with-trend entries — leave it OFF on trend-followers.
    require_swing_room = False
    swing_room_tf = "M5"        # timeframe for the swing scan (finer than support M15)
    swing_room_lookback = 48    # bars to scan (48 x M5 = ~4h of swings)
    swing_room_strength = 2     # fractal pivot: extreme vs this many bars EACH side
    swing_room_atr = 0.8        # block within this many ATRs of the adverse swing edge
    swing_room_atr_period = 14

    def _support_level(self, ctx, direction):
        """The recent swing level that matters for `direction` and is CLOSEST to price
        (above OR below): a swing LOW (support) for a SELL, a swing HIGH (resistance)
        for a BUY. Returns (level, new_extreme). new_extreme = price is already
        at/through the range edge (a fresh low for SELL / high for BUY). (None, False)
        if there is not enough data (so the guard does not block)."""
        s = self.support_strength
        bars = ctx.bars_at(self.support_tf, self.support_lookback)
        if not bars or len(bars) < (2 * s + 1):
            return None, False
        price = ctx.mid
        if direction == "SELL":
            levels = [bars[i]["low"] for i in range(s, len(bars) - s)
                      if all(bars[i]["low"] <= bars[i + k]["low"]
                             for k in range(-s, s + 1) if k)]
            rng = min(b["low"] for b in bars)
            new_extreme = price <= rng
        else:
            levels = [bars[i]["high"] for i in range(s, len(bars) - s)
                      if all(bars[i]["high"] >= bars[i + k]["high"]
                             for k in range(-s, s + 1) if k)]
            rng = max(b["high"] for b in bars)
            new_extreme = price >= rng
        if not levels:
            return rng, new_extreme
        return min(levels, key=lambda v: abs(v - price)), new_extreme

    def _no_room(self, ctx, direction):
        """(blocked, why): block an entry HUGGING a recent swing level — a SELL within
        `support_buffer` of a support (shorting into it, OR just after a FALSE-break
        below it), a BUY within `support_buffer` of a resistance — or already at the
        range extreme (a new low/high). Treats the level as a ZONE (either side), so a
        fresh break no longer flips 'skip' to 'allow'. Clear of the zone -> allowed."""
        if not getattr(self, "require_room", False):
            return False, ""
        level, new_extreme = self._support_level(ctx, direction)
        if level is None:
            return False, ""                       # no data -> don't block
        if new_extreme:
            return True, f"at a new {'low' if direction == 'SELL' else 'high'}"
        dist = abs(ctx.mid - level)
        if dist < self.support_buffer:
            lvl = "support" if direction == "SELL" else "resistance"
            where = "below" if ((direction == "SELL") == (ctx.mid < level)) else "above"
            return True, (f"${dist:.2f} {where} {lvl} {level:.2f} "
                          f"(need ${self.support_buffer:.2f} clear)")
        return False, ""

    def _nearest_swing(self, ctx, direction, tf, lookback, strength):
        """Nearest fractal swing extreme for `direction` on `tf`: a swing LOW for a
        SELL, a swing HIGH for a BUY (closest to price by distance). Returns
        (level, beyond) where beyond = price is already at/through the scan's extreme
        (a fresh low for SELL / high for BUY). (None, False) if not enough data."""
        s = max(1, int(strength))
        bars = ctx.bars_at(tf, int(lookback))
        if not bars or len(bars) < (2 * s + 1):
            return None, False
        price = ctx.mid
        if direction == "SELL":
            levels = [bars[i]["low"] for i in range(s, len(bars) - s)
                      if all(bars[i]["low"] <= bars[i + k]["low"]
                             for k in range(-s, s + 1) if k)]
            edge = min(b["low"] for b in bars)
            beyond = price <= edge
        else:
            levels = [bars[i]["high"] for i in range(s, len(bars) - s)
                      if all(bars[i]["high"] >= bars[i + k]["high"]
                             for k in range(-s, s + 1) if k)]
            edge = max(b["high"] for b in bars)
            beyond = price >= edge
        if not levels:
            return edge, beyond
        return min(levels, key=lambda v: abs(v - price)), beyond

    def _swing_room_block(self, ctx, direction):
        """(blocked, why): block a FADE basket opened too close to the adverse swing
        extreme — a SELL hugging/through the nearest swing LOW, a BUY hugging/through
        the nearest swing HIGH. Buffer is ATR-scaled. None data / ATR -> don't block."""
        if not getattr(self, "require_swing_room", False):
            return False, ""
        tf = getattr(self, "swing_room_tf", "M5")
        level, beyond = self._nearest_swing(
            ctx, direction, tf, getattr(self, "swing_room_lookback", 48),
            getattr(self, "swing_room_strength", 2))
        if level is None:
            return False, ""                       # no data -> don't block
        extreme = "low" if direction == "SELL" else "high"
        if beyond:
            return True, f"at/through a swing {extreme}"
        atr = ctx.atr_at(getattr(self, "swing_room_atr_period", 14), tf)
        buf = (atr or 0.0) * getattr(self, "swing_room_atr", 0.8)
        if buf <= 0:
            return False, ""                       # no ATR -> don't block
        dist = abs(ctx.mid - level)
        if dist < buf:
            return True, (f"${dist:.2f} from swing {extreme} {level:.2f} "
                          f"(need ${buf:.2f} = {getattr(self, 'swing_room_atr', 0.8)}×ATR)")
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
        """Run the entry guards. Returns (blocked, why) — why is the first reason that
        blocks (support/room -> swing-room -> RSI)."""
        blocked, why = self._no_room(ctx, direction)
        if blocked:
            return True, why
        blocked, why = self._swing_room_block(ctx, direction)
        if blocked:
            return True, why
        return self._rsi_block(ctx, direction)
