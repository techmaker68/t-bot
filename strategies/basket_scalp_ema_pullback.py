"""
Strategy — "Basket Scalp — EMA Pullback (5m bias / 1m trigger)"

A basket scalper with a MUCH more selective, multi-timeframe ENTRY than the plain
grid basket scalp. The basket MANAGEMENT is unchanged (burst-open same-side 0.01
lots, close the WHOLE basket at +profit_target or the safety basket_stop, no
trend-flip exit); only WHEN and WHICH WAY it opens differs. No recovery legs — this
is deliberately the plain basket scalp so the ENTRY idea can be tested in isolation.

ENTRY RULE (from the user's research)
  BIAS — from CONFIRMED higher-timeframe candles (bias_tf, default M5):
    * Bullish : close > EMA20, EMA6 > EMA20, and EMA20 is RISING.
    * Bearish : close < EMA20, EMA6 < EMA20, and EMA20 is FALLING.
    * Neutral : anything else -> SKIP (open nothing; do not force a side).
    Rising/falling is judged from CLOSED bars (EMA20 now vs one closed bar ago),
    so the bias does not flip intrabar.

  TRIGGER — on the lower timeframe (entry_tf, default M1), only while the bias is
  directional:
    * Bullish : wait for a 1m PULLBACK to the entry EMA (a completed 1m candle
      trades down to/through EMA9), THEN a completed 1m candle that RECLAIMS EMA9
      (closes back above it) AND closes ABOVE the previous 1m candle's HIGH.
    * Bearish : mirror — pullback UP to EMA9, then a completed candle closes BELOW
      EMA9 AND below the previous candle's LOW.
  When both align, the basket opens (burst) in the bias direction.

A manual trend override from the dashboard forces the side and bypasses the 1m
trigger (open now). The EMA lengths / timeframes are starting points, not claimed
optimal — backtest and tune. Demo first, fixed 0.01 lot, no martingale.

BACKTEST NOTE: run this at M1 (so the simulator has the 1m bars the trigger needs;
it aggregates them to M5 for the bias). At M5 there is no 1m data, so the trigger
never fires and you get no trades.
"""

from .grid_basket_scalp import GridBasketScalp
from .base import Decision


class BasketScalpEmaPullback(GridBasketScalp):
    key = "basket_scalp_ema_pullback"
    name = "Basket Scalp — EMA Pullback (5m bias / 1m trigger)"
    description = ("Basket scalper with a selective multi-timeframe entry: a 5m "
                  "EMA bias (close/EMA6/EMA20 + EMA20 slope, or SKIP if neutral) "
                  "plus a 1m pullback-to-EMA9-then-reclaim trigger. Same +$ target "
                  "/ safety-stop basket management, no recovery. Demo only.")

    # --- BIAS (higher timeframe) ---
    bias_tf = "M5"
    bias_ema_fast = 6
    bias_ema_slow = 20
    # --- TRIGGER (lower timeframe) ---
    entry_tf = "M1"
    entry_ema = 9

    # --- ATR STRETCH GUARD (anti-chasing) ---
    # Skip an entry when price is already extended more than `stretch_atr` ATRs
    # from the bias-timeframe slow EMA (EMA20), measured in bias-timeframe ATR
    # units — i.e. don't short a market already stretched far BELOW the 5m EMA20
    # (or buy one far above). It avoids chasing but does NOT replace a support/room
    # check (that is a separate, later addition).
    #
    # DEFAULT OFF (0): this measures distance from the SLOW EMA20, and in any real
    # trend price sits naturally far from that lagging line — so a tight value
    # blocks the very trend entries you want (testing showed 2.5 blocks ALL entries
    # in a steady trend). Turn it on and TUNE via backtest; sensible values are
    # LOOSE (e.g. 4–6), high enough to pass normal trend pullbacks and only reject
    # genuinely extreme extension.
    stretch_atr = 0.0
    atr_period = 14

    # --- TRAILING PROFIT (replaces the fixed +$ target) ---
    # Because entries are selective (fewer baskets), aim for more per basket: let a
    # basket RUN instead of closing at a fixed +$ target. Once combined profit
    # reaches `trail_arm`, arm the trail; then close when it gives back
    # `trail_giveback` from its peak. So a basket that reaches +$3.5 and keeps going
    # locks in near its high; one that reaches +$3.5 then fades $1 closes at +$2.5.
    # trail_giveback = 0 -> trailing OFF (fall back to the fixed profit_target).
    # FLOOR: once a basket has been green by `trail_floor`, lock it — if it falls
    # back to the floor it closes there (so a basket that reaches +$3.4 but never
    # arms the trail still banks ~+$2.5 instead of riding back to the stop). Once the
    # trail arms (+$3.5), its peak-giveback lock takes over (always >= the floor).
    # Below the floor there is still NO lock (it rides). trail_floor = 0 -> no floor.
    # INVARIANT: keep trail_arm - trail_giveback >= trail_floor, else an armed basket
    # could exit BELOW the floor (a higher peak banking less). Here 3.5 - 1.0 = 2.5.
    # NOTE: the floor is a P&L TRIGGER on floating P&L, not a guaranteed fill — on a
    # fast reversal the 1s loop and the 6-leg market close land the realized below
    # it. Raising the floor lifts where the trigger fires, so realized lands higher.
    trail_arm = 3.5
    trail_giveback = 1.0
    trail_floor = 2.5

    # --- SUPPORT / ROOM GUARD (don't short into a support zone / at a new low) ---
    # Reconstructed from the live data: the baskets that blew up were SELLs opened
    # right at the bottom of the recent range (a support zone) where price then
    # reversed UP. This gate skips a short when price is already at/through the recent
    # range low (a fresh new low) OR has too little price room DOWN to the nearest
    # swing-low support; it mirror-blocks longs into resistance. LOOSE by design:
    # tuning showed a tight threshold just bleeds normal winners — its value is
    # blocking the rare "short the bottom" disaster. require_room = False -> off.
    require_room = True
    support_tf = "M15"          # timeframe for the support/resistance scan
    support_lookback = 16       # bars to scan (16 x M15 = ~4h)
    support_strength = 2        # swing pivot: low < this many bars on EACH side
    support_buffer = 2.0        # min price room ($) to support/resistance, else skip

    # --- RSI EXHAUSTION FILTER (don't short oversold / buy overbought) ---
    # Oversold = the down-move is exhausted and likely to bounce — exactly when a
    # fresh short gets trapped; overbought mirrors for longs. use_rsi = False -> off.
    use_rsi = True
    rsi_tf = "M5"
    rsi_period = 14
    rsi_oversold = 28.0         # skip SELL when RSI below this
    rsi_overbought = 72.0       # skip BUY  when RSI above this

    def __init__(self, config):
        super().__init__(config)
        self._pb_dir = None      # direction currently tracked for a pullback
        self._pulled = False     # a pullback to the entry EMA has occurred
        self._last_bar_t = None  # time of the last 1m bar processed by the trigger
        self._peak = 0.0         # best combined pnl this basket has reached
        self._armed = False      # trail armed (peak reached trail_arm)
        # Default no-op logger; the engine overrides it with the real one, and the
        # backtester no-ops it. So entry audit lines appear live but never in sims.
        self.log = getattr(self, "log", lambda _m: None)

    def _entry_summary(self, ctx, direction, note=""):
        """One-line audit of WHY a basket opened: the 5m bias inputs and the 1m
        pullback/reclaim candle. Logged on every entry so entries are verifiable."""
        def f(x):
            return f"{x:.3f}" if isinstance(x, (int, float)) else "n/a"
        ef = ctx.ema_at(self.bias_ema_fast, self.bias_tf, 0)
        es = ctx.ema_at(self.bias_ema_slow, self.bias_tf, 0)
        esp = ctx.ema_at(self.bias_ema_slow, self.bias_tf, 1)
        b5 = ctx.bar_at(self.bias_tf, 0)
        e9 = ctx.ema_at(self.entry_ema, self.entry_tf, 0)
        cur = ctx.bar_at(self.entry_tf, 0)
        prev = ctx.bar_at(self.entry_tf, 1)
        slope = ("rising" if (isinstance(es, float) and isinstance(esp, float) and es > esp)
                 else "falling" if (isinstance(es, float) and isinstance(esp, float) and es < esp)
                 else "flat")
        parts = [f"ENTRY {direction} @ {f(ctx.mid)}{(' ' + note) if note else ''}"]
        if b5:
            parts.append(f"| 5m: close {f(b5.get('close'))} vs EMA20 {f(es)}, "
                         f"EMA6 {f(ef)}, EMA20 {slope} (prev {f(esp)})")
        if cur and prev:
            ref = f"prev-high {f(prev.get('high'))}" if direction == "BUY" else f"prev-low {f(prev.get('low'))}"
            parts.append(f"| 1m: reclaim close {f(cur.get('close'))} vs EMA9 {f(e9)}, {ref}")
        lvl, _nx = self._support_level(ctx, direction)
        if isinstance(lvl, float):
            room = (ctx.mid - lvl) if direction == "SELL" else (lvl - ctx.mid)
            kind = "supp" if direction == "SELL" else "res"
            parts.append(f"| room {room:+.2f} to {kind} {f(lvl)}")
        rv = ctx.rsi_at(self.rsi_period, self.rsi_tf)
        if isinstance(rv, (int, float)):
            parts.append(f"| RSI {rv:.0f}")
        return " ".join(parts)

    # -- 5m bias --------------------------------------------------------------
    def _bias(self, ctx):
        ef = ctx.ema_at(self.bias_ema_fast, self.bias_tf, 0)
        es = ctx.ema_at(self.bias_ema_slow, self.bias_tf, 0)
        es_prev = ctx.ema_at(self.bias_ema_slow, self.bias_tf, 1)
        bar = ctx.bar_at(self.bias_tf, 0)
        if ef is None or es is None or es_prev is None or bar is None:
            return None                      # not enough history -> not ready
        close = bar["close"]
        if close > es and ef > es and es > es_prev:
            return "BUY"
        if close < es and ef < es and es < es_prev:
            return "SELL"
        return None                          # neutral -> skip

    def signal(self, ctx):
        """Direction a new basket would open (for the dashboard trend display and
        entry gating). Manual override wins; else the 5m bias."""
        ov = getattr(ctx, "trend_override", None)
        if ov in ("BUY", "SELL"):
            return ov
        return self._bias(ctx)

    # -- open-basket management (trailing profit + safety stop + top-up) ------
    def _reset_exit(self):
        self._peak = 0.0
        self._armed = False

    def _manage(self, ctx):
        """Manage an OPEN basket: catastrophe stop, trailing profit (or the fixed
        target if trailing is off), and top up to max_trades — like the plain
        basket scalp but with a trailing exit instead of a fixed +$ target."""
        stop = self._p("basket_stop", "BASKET_STOP")
        if ctx.pnl <= stop:                       # catastrophe safety stop first
            self._reset_exit()
            return Decision.close("stop")

        give = getattr(self, "trail_giveback", 0.0) or 0.0
        if give > 0:                              # TRAILING mode
            if ctx.pnl > self._peak:
                self._peak = ctx.pnl
            floor = getattr(self, "trail_floor", 0.0) or 0.0
            if not self._armed and self._peak >= self.trail_arm:
                self._armed = True
            if self._armed:                       # armed: trail the peak
                if (self._peak - ctx.pnl) >= give:
                    self._reset_exit()
                    return Decision.close("trail")
            elif floor > 0 and self._peak >= floor:  # floor locked (pre-arm)
                if ctx.pnl <= floor:
                    self._reset_exit()
                    return Decision.close("floor")
        else:                                     # fixed-target mode (trail off)
            if ctx.pnl >= self._p("profit_target", "PROFIT_TARGET"):
                self._reset_exit()
                return Decision.close("target")

        # Top up to the full basket (same burst-stack management as the parent).
        max_trades = self._p("max_trades", "MAX_TRADES")
        if ctx.count < max_trades:
            return Decision.add(ctx.direction, self.lot_for(ctx.count + 1))
        tag = " [armed]" if self._armed else ""
        return Decision.hold(
            f"holding {ctx.count} / peak {self._peak:+.1f}{tag}")

    # -- 1m pullback + reclaim trigger ---------------------------------------
    def _reset_trigger(self):
        self._pb_dir = None
        self._pulled = False
        self._last_bar_t = None

    def _entry_trigger(self, ctx, direction):
        """Pull back to the entry EMA on ONE completed candle, THEN reclaim +
        break the prior candle on a LATER completed candle. The pullback and the
        trigger are always SEPARATE candles — the reclaim is checked first (against
        a pullback recorded earlier), so a single candle can never do both."""
        ema = ctx.ema_at(self.entry_ema, self.entry_tf, 0)   # 1m EMA9, last closed
        cur = ctx.bar_at(self.entry_tf, 0)                   # last completed 1m bar
        prev = ctx.bar_at(self.entry_tf, 1)                  # the one before it
        if ema is None or cur is None or prev is None:
            return False
        if self._pb_dir != direction:                        # bias changed -> reset
            self._pb_dir = direction
            self._pulled = False
            self._last_bar_t = None
        # Act ONCE per newly-completed 1m candle (the live loop runs ~1/s, but the
        # last completed bar is stable within the minute).
        t = cur.get("time")
        if t is not None and t == self._last_bar_t:
            return False
        self._last_bar_t = t
        if direction == "BUY":
            # reclaim FIRST (needs a pullback from a PRIOR candle), then mark this
            # candle as a pullback for a FUTURE trigger.
            if self._pulled and cur["close"] > ema and cur["close"] > prev["high"]:
                self._pulled = False                         # consume the setup
                return True
            if cur["low"] <= ema:
                self._pulled = True
        else:  # SELL
            if self._pulled and cur["close"] < ema and cur["close"] < prev["low"]:
                self._pulled = False
                return True
            if cur["high"] >= ema:
                self._pulled = True
        return False

    def _too_extended(self, ctx, direction):
        """True when price is already stretched more than `stretch_atr` ATRs from
        the bias-timeframe slow EMA (anti-chasing). 0/None ATR data -> not blocked."""
        s = getattr(self, "stretch_atr", 0.0) or 0.0
        if s <= 0:
            return False
        es = ctx.ema_at(self.bias_ema_slow, self.bias_tf, 0)   # 5m EMA20
        atr = ctx.atr_at(self.atr_period, self.bias_tf)        # 5m ATR
        if es is None or atr is None or atr <= 0:
            return False
        dist = (ctx.mid - es) if direction == "BUY" else (es - ctx.mid)
        return dist > s * atr

    # -- support / room guard -------------------------------------------------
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

    # -- decision -------------------------------------------------------------
    def evaluate(self, ctx):
        # An OPEN basket is managed with the trailing exit + safety stop + top-up.
        if ctx.count > 0:
            return self._manage(ctx)

        # Flat -> make sure the trailing state is clean for the next basket.
        self._reset_exit()

        # FLAT: a manual override forces the side and skips the trigger.
        ov = getattr(ctx, "trend_override", None)
        if ov in ("BUY", "SELL"):
            self._reset_trigger()
            self.log(self._entry_summary(ctx, ov, note="[manual override]"))
            return Decision.open(ov, self.lot_for(1))

        # Otherwise require BOTH the 5m bias AND the 1m pullback/reclaim trigger.
        direction = self._bias(ctx)
        if direction is None:
            self._reset_trigger()
            return Decision.hold("neutral 5m bias — no new entries")
        if not self._entry_trigger(ctx, direction):
            return Decision.hold(f"{direction} bias — awaiting 1m pullback/reclaim")
        # Anti-chasing: skip if price is already stretched too far from the 5m EMA20.
        if self._too_extended(ctx, direction):
            self.log(f"SKIP {direction} @ {ctx.mid:.3f} overextended "
                     f"(>{self.stretch_atr} ATR from {self.bias_tf} EMA{self.bias_ema_slow})")
            return Decision.hold(
                f"{direction} trigger — skipped, overextended (>{self.stretch_atr} ATR "
                f"from {self.bias_tf} EMA{self.bias_ema_slow})")
        # Support/room guard: don't short into support / at a new low (mirror longs).
        blocked, why = self._no_room(ctx, direction)
        if blocked:
            self.log(f"SKIP {direction} @ {ctx.mid:.3f} — {why}")
            return Decision.hold(f"{direction} trigger — skipped, {why}")
        # RSI exhaustion guard: don't short oversold / buy overbought.
        rblocked, rwhy = self._rsi_block(ctx, direction)
        if rblocked:
            self.log(f"SKIP {direction} @ {ctx.mid:.3f} — {rwhy}")
            return Decision.hold(f"{direction} trigger — skipped, {rwhy}")
        # Entry confirmed — log the full bias + trigger audit line, then open.
        self.log(self._entry_summary(ctx, direction))
        return Decision.open(direction, self.lot_for(1))
