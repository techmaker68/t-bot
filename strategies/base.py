"""
strategies/base.py — the strategy framework.

A strategy makes the DECISIONS (open? which side? add to grid? close?). The
engine handles the MECHANICS (placing/closing orders, tracking the basket,
recording, reconnecting). This split lets us write many strategies as small,
self-contained files and switch between them from config.py.

To add a strategy: create strategies/<name>.py with a class subclassing
Strategy, give it a unique `key`, `name`, `description`, implement `evaluate()`
(and optionally `signal()` for the dashboard's direction display), then register
it in strategies/__init__.py.
"""


class Decision:
    """What the strategy wants the engine to do this tick."""
    HOLD = "hold"          # do nothing
    OPEN = "open"          # open the first trade of a new basket (needs direction)
    ADD = "add"            # add one trade to the basket (needs direction)
    CLOSE = "close"        # close the WHOLE basket (needs reason)
    CLOSE_ONE = "close_one"  # close ONE position by ticket (e.g. harvest a hedge)

    def __init__(self, kind=HOLD, direction=None, reason=None, note=None,
                 lot=None, ticket=None, burst=None, tickets=None):
        self.kind = kind
        self.direction = direction     # 'BUY' | 'SELL'
        self.reason = reason           # e.g. 'target' | 'stop' (for CLOSE)
        self.note = note               # short human note for the UI (for HOLD)
        self.lot = lot                 # volume for OPEN/ADD (None = engine default)
        self.ticket = ticket           # position ticket for CLOSE_ONE
        self.burst = burst             # ADD: open this many same-side legs at once
        self.tickets = tickets         # CLOSE_ONE: close ALL these tickets in one cycle

    @classmethod
    def hold(cls, note=None):
        return cls(cls.HOLD, note=note)

    @classmethod
    def open(cls, direction, lot=None):
        return cls(cls.OPEN, direction=direction, lot=lot)

    @classmethod
    def add(cls, direction, lot=None, burst=None):
        """burst=N opens N same-side legs in ONE engine cycle (not one per loop)."""
        return cls(cls.ADD, direction=direction, lot=lot, burst=burst)

    @classmethod
    def close(cls, reason):
        return cls(cls.CLOSE, reason=reason)

    @classmethod
    def close_one(cls, ticket, note=None):
        return cls(cls.CLOSE_ONE, ticket=ticket, note=note)

    @classmethod
    def close_many(cls, tickets, note=None):
        """Close a specific SET of tickets in ONE cycle (burst), e.g. a recovery
        group — without touching the rest of the basket."""
        return cls(cls.CLOSE_ONE, tickets=list(tickets), note=note)


class Context:
    """Everything a strategy needs to decide, for one tick."""

    def __init__(self, symbol, tick, positions, pnl, basket_direction,
                 mt5c, config, realized=0.0, last_action_price=None,
                 prev_mid=None, trend_override=None):
        self.symbol = symbol
        self.tick = tick
        self.bid = tick.bid
        self.ask = tick.ask
        self.mid = (tick.bid + tick.ask) / 2
        self.positions = positions
        self.pnl = pnl                        # floating P&L of OPEN positions
        self.count = len(positions)
        self.direction = basket_direction     # side of the open basket, or None
        # realized = profit already BANKED this round (e.g. from harvested
        # hedges). total = pnl + realized is the true round P&L for exits.
        self.realized = realized
        self.total = pnl + realized
        # price of the last trade opened / hedge harvested this round (for
        # spacing the next add). None until the first trade opens.
        self.last_action_price = last_action_price
        # mid price from the previous loop, for a price-direction check.
        self.prev_mid = prev_mid
        # Manual trend override from the dashboard: 'BUY'/'SELL' forces new-basket
        # direction; None = auto (strategy decides normally).
        self.trend_override = trend_override
        self._mt5c = mt5c
        self.config = config

    def ma(self, period, shift=0):
        """Moving average of closes on config.TIMEFRAME (shift for slope)."""
        return self._mt5c.moving_average(self.symbol, period, shift)

    def ema(self, period, shift=0):
        """Exponential moving average of closes on config.TIMEFRAME (completed
        bars only; shift for slope). None if the data source can't provide it."""
        fn = getattr(self._mt5c, "ema", None)
        return fn(self.symbol, period, shift) if fn else None

    def ema_at(self, period, timeframe, shift=0):
        """EMA of closes on an EXPLICIT timeframe (e.g. 'M5'/'M1'), completed bars
        only. For multi-timeframe strategies. None if the data source can't provide
        it (so a strategy must treat None as 'not ready' and hold)."""
        fn = getattr(self._mt5c, "ema_at", None)
        return fn(self.symbol, period, timeframe, shift) if fn else None

    def bar_at(self, timeframe, shift=0):
        """OHLC dict (time/open/high/low/close) of the last COMPLETED bar on an
        EXPLICIT timeframe (shift>0 = older). None if unavailable."""
        fn = getattr(self._mt5c, "closed_bar_at", None)
        return fn(self.symbol, timeframe, shift) if fn else None

    def atr_at(self, period, timeframe):
        """Average True Range (PRICE units) over `period` bars on an EXPLICIT
        timeframe. For multi-timeframe strategies. None if unavailable."""
        fn = getattr(self._mt5c, "atr_at", None)
        return fn(self.symbol, period, timeframe) if fn else None

    def bars_at(self, timeframe, n):
        """The last `n` COMPLETED bars (oldest->newest) on an EXPLICIT timeframe,
        each a dict(time, open, high, low, close). For support/resistance scans.
        None if unavailable."""
        fn = getattr(self._mt5c, "recent_bars_at", None)
        return fn(self.symbol, timeframe, n) if fn else None

    def live_bars_at(self, timeframe, n):
        """The last `n` bars INCLUDING the still-forming bar (the LAST one REPAINTS
        every tick) on an EXPLICIT timeframe, oldest->newest. For intrabar
        chart-matching strategies that must react before a bar closes. None if the
        source can't provide it (e.g. backtest / offline) — the caller should fall
        back to bars_at() (completed bars) in that case."""
        fn = getattr(self._mt5c, "live_bars_at", None)
        return fn(self.symbol, timeframe, n) if fn else None

    def rsi_at(self, period, timeframe):
        """Wilder's RSI(`period`) on an EXPLICIT timeframe (0..100). ~<30 oversold,
        ~>70 overbought. For momentum/exhaustion filters. None if unavailable."""
        fn = getattr(self._mt5c, "rsi_at", None)
        return fn(self.symbol, period, timeframe) if fn else None

    def trend_close(self, shift=0):
        """Close of the latest fully-formed candle, for 'candle closed above/below
        a line' trend rules. Falls back to the live mid if unavailable."""
        fn = getattr(self._mt5c, "last_closed_close", None)
        if fn is None:
            return self.mid
        v = fn(self.symbol, shift)
        return self.mid if v is None else v

    def atr(self, period):
        """Average True Range over `period` bars on config.TIMEFRAME (a volatility
        gauge, in PRICE units). None if the data source can't provide it."""
        fn = getattr(self._mt5c, "atr", None)
        return fn(self.symbol, period) if fn else None

    def range_ratio(self, period):
        """Latest candle's high-low range / average range over the prior `period`
        bars. >1 = the latest candle is bigger than usual (a spike). None if the
        data source can't provide it or there isn't enough history."""
        fn = getattr(self._mt5c, "range_ratio", None)
        return fn(self.symbol, period) if fn else None

    def er(self, period):
        """Kaufman Efficiency Ratio over `period` closes: |net move| / sum of
        bar-to-bar moves. ~1 = clean directional trend, ~0 = choppy/range. None
        if the data source can't provide it or there isn't enough history."""
        fn = getattr(self._mt5c, "efficiency_ratio", None)
        return fn(self.symbol, period) if fn else None

    def worst_entry(self, direction):
        """The entry to grid from: lowest for BUY, highest for SELL."""
        prices = [p.price_open for p in self.positions]
        if not prices:
            return None
        return min(prices) if direction == "BUY" else max(prices)

    def balance(self):
        """Live REALIZED account balance (account currency), or None if the data
        source can't provide it (e.g. backtest / offline). A strategy that sizes
        or gates off balance must treat None as 'unknown' and not block on it."""
        fn = getattr(self._mt5c, "account_balance", None)
        return fn() if fn else None


class Strategy:
    """Base class. Subclass and implement evaluate()."""
    key = "base"
    name = "Base"
    description = "Base strategy (do nothing)."

    # --- shared ADX trend-strength ENTRY filter (0 = off) -----------------------
    # When adx_min > 0, a new OPEN or a grid ADD is only allowed while Wilder
    # ADX(adx_period) on adx_tf is >= adx_min (i.e. the market is trending, not
    # chopping). EXITS are never blocked. Backtesting showed ADX(14) >= 30 on M5
    # lifts several basket-scalp variants' PF (see the per-strategy adx_min set on
    # the strategies it helped). A live global kill-switch (config.ADX_FILTER_ENABLED,
    # default True) can disable ALL ADX filters at once without touching code.
    adx_min    = 0.0       # require ADX >= this to OPEN/ADD; 0 = filter off
    adx_period = 14        # Wilder ADX period
    adx_tf     = "M5"      # timeframe the ADX is measured on

    # --- HYBRID entry cadence (entries only on a NEW bar; exits every cycle) -----
    # When entries_on_new_bar_only is True, a new OPEN or a grid ADD is only taken
    # on the FIRST engine cycle of each new entry_bar_tf bar — NOT every ~1s loop.
    # EXITS (CLOSE/CLOSE_ONE) are NEVER gated, so the +$ target and safety stop
    # still run every cycle. This is the "bar-timed entries + 1s stop" design that
    # was the only cadence to survive live-faithful tick/second backtesting: letting
    # entries fire every loop makes a basket scalper stack a leg on every intra-bar
    # wiggle and it collapses (see session research 2026-11-06).
    entries_on_new_bar_only = False
    entry_bar_tf            = "M5"

    # --- shared MACD direction-agreement ENTRY filter (off by default) ----------
    # When macd_filter is True, an OPEN/ADD is only allowed when the MACD histogram
    # on macd_tf AGREES with the trade direction (BUY needs hist > 0, SELL needs
    # hist < 0). EXITS are never blocked. Pairs with the ADX gate on the hybrid
    # strategies. Same maths live and in backtest (completed bars only, no look-ahead).
    macd_filter  = False
    macd_fast    = 12
    macd_slow    = 26
    macd_signal  = 9
    macd_tf      = "M5"

    # --- OPTIONAL per-strategy CHOP FILTER (trend-quality entry gate; default OFF) --
    # A strategy opts in by setting `chop_key` to its ON/OFF config flag name (e.g.
    # "CHOP_AICHAN", a bool) AND `chop_gauge` to the ONE LuxAlgo gauge that helped it in
    # research ("RWI" or "TQC"). When the flag is True, a NEW OPEN/ADD is only allowed while
    # that gauge on completed M5 bars says the market is trending (see chop_filter.py); False
    # = no gate (default). EXITS are never gated; fails OPEN on warm-up. chop_key = None ->
    # the strategy never gates.
    chop_key   = None
    chop_gauge = None   # "RWI" | "TQC" — which gauge this strategy uses when its flag is ON

    # Bar-timeframe -> seconds, for the entries-on-new-bar gate.
    _TF_SECONDS = {"M1": 60, "M3": 180, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600}

    def __init__(self, config):
        self.config = config
        self._last_entry_bar = None    # bucket of the last cycle (hybrid cadence)

    def signal(self, ctx):
        """Direction a NEW basket would open right now ('BUY'/'SELL'/None).

        Used only for the dashboard's 'trend' display. None = would not open.
        """
        return None

    def evaluate(self, ctx):
        """Return a Decision for this tick. Must be implemented by subclasses."""
        raise NotImplementedError

    # -- engine/backtest entry point: run evaluate(), then apply SHARED entry
    #    filters (ADX). Keep strategy files focused on their own logic; the gate
    #    lives here so it applies uniformly and is never double-counted. ----------
    def decide(self, ctx):
        # Track the entry-bar bucket on EVERY cycle so the "new bar" edge is seen on
        # the first loop of each bar (exactly as the backtest hybrid gate did). Cheap
        # and harmless for strategies that don't use the hybrid cadence.
        new_bar = self._mark_entry_bar(ctx)
        d = self.evaluate(ctx)
        if d is None or d.kind not in (Decision.OPEN, Decision.ADD):
            return d                       # exits / holds pass straight through
        # Check the trend FILTERS first, EVERY cycle, so the dashboard shows the
        # REAL reason an entry is held — e.g. "ranging: ADX 14<30" while gold chops
        # — instead of only the bar-timing wait. (Entries still fire only on a new
        # bar; see the final gate below. Order: ADX -> MACD -> new-bar.)
        # --- ADX trend-strength gate --------------------------------------------
        thr = float(getattr(self, "adx_min", 0) or 0)
        if thr > 0 and getattr(self.config, "ADX_FILTER_ENABLED", True):
            a = self._adx_value(ctx)
            if a is None or a < thr:
                shown = "n/a" if a is None else f"{a:.0f}"
                return Decision.hold(f"ranging: ADX {shown}<{thr:g}")
        # --- MACD direction-agreement gate --------------------------------------
        if getattr(self, "macd_filter", False):
            h = self._macd_hist(ctx)
            if h is None:
                return Decision.hold("MACD warmup")
            if d.direction == "BUY" and h <= 0:
                return Decision.hold("MACD not bullish yet")
            if d.direction == "SELL" and h >= 0:
                return Decision.hold("MACD not bearish yet")
        # --- CHOP FILTER: optional per-strategy trend-quality gate (default OFF) -
        mode = self._chop_mode()
        if mode != "OFF":
            from .chop_filter import allows
            if not allows(ctx, mode, self.config):
                return Decision.hold(f"chop filter ({mode}): ranging")
        # --- HYBRID CADENCE: filters pass -> enter only on a NEW bar -------------
        if getattr(self, "entries_on_new_bar_only", False) and not new_bar:
            return Decision.hold(f"trend OK — waiting for {self.entry_bar_tf} bar close")
        return d

    def _mark_entry_bar(self, ctx):
        """Update the current entry-bar bucket; return True on the FIRST cycle of a
        new bar. Used by the entries-on-new-bar hybrid gate (a no-op otherwise)."""
        sec = self._TF_SECONDS.get(getattr(self, "entry_bar_tf", "M5"), 300) or 300
        t = int(getattr(ctx.tick, "time", 0) or 0)
        cur = t // sec
        prev = getattr(self, "_last_entry_bar", None)
        self._last_entry_bar = cur
        return cur != prev

    def _chop_mode(self):
        """The active chop-filter gauge: "RWI"/"TQC" when this strategy's ON/OFF config flag
        (named by `chop_key`) is True, else "OFF". Strategies without chop_key never gate."""
        k = getattr(self, "chop_key", None)
        if not k or not getattr(self.config, k, False):
            return "OFF"
        return str(getattr(self, "chop_gauge", None) or "OFF").upper()

    def _macd_hist(self, ctx):
        """MACD histogram (macd line - signal) on macd_tf from completed bars.
        >0 bullish momentum, <0 bearish. None until enough history. Same maths live
        and in backtest (completed bars only, no look-ahead)."""
        fast = int(self.macd_fast); slow = int(self.macd_slow); sig = int(self.macd_signal)
        need = max(slow * 3 + sig, 60)
        bars = ctx.bars_at(getattr(self, "macd_tf", "M5"), need)
        if not bars or len(bars) < slow + sig:
            return None
        closes = [b["close"] for b in bars]

        def _ema(vals, p):
            k = 2.0 / (p + 1); e = None; out = []
            for v in vals:
                e = v if e is None else (v - e) * k + e
                out.append(e)
            return out

        line = [f - s for f, s in zip(_ema(closes, fast), _ema(closes, slow))]
        signal = _ema(line, sig)
        return line[-1] - signal[-1]

    def _adx_value(self, ctx):
        """Wilder ADX(adx_period) on adx_tf from completed bars (windowed; no
        look-ahead). None until enough history. Same maths live and in backtest."""
        p = int(self.adx_period)
        if p < 2:
            return None
        need = max(p * 6, 60)                 # enough window for the smoothing to settle
        bars = ctx.bars_at(self.adx_tf, need)
        if not bars or len(bars) < p * 2 + 2:
            return None
        n = len(bars)
        tr = [0.0] * n; pdm = [0.0] * n; ndm = [0.0] * n
        for i in range(1, n):
            h = bars[i]["high"]; l = bars[i]["low"]
            ph = bars[i - 1]["high"]; pl = bars[i - 1]["low"]; pc = bars[i - 1]["close"]
            tr[i] = max(h - l, abs(h - pc), abs(l - pc))
            up = h - ph; dn = pl - l
            pdm[i] = up if (up > dn and up > 0) else 0.0
            ndm[i] = dn if (dn > up and dn > 0) else 0.0
        atr = sum(tr[1:p + 1]); spd = sum(pdm[1:p + 1]); snd = sum(ndm[1:p + 1])
        dxs = []
        for i in range(p + 1, n):
            atr = atr - atr / p + tr[i]
            spd = spd - spd / p + pdm[i]
            snd = snd - snd / p + ndm[i]
            if atr <= 0:
                continue
            pdi = 100 * spd / atr; ndi = 100 * snd / atr; s = pdi + ndi
            dxs.append(100 * abs(pdi - ndi) / s if s > 0 else 0.0)
        if len(dxs) < p:
            return None
        adx = sum(dxs[:p]) / p
        for d in dxs[p:]:
            adx = (adx * (p - 1) + d) / p
        return adx

    def _dmi(self, ctx, tf="M5", period=14):
        """DI+/DI- (Wilder-smoothed) on completed `tf` bars, matching the pasted
        BeikabuOyaji DMI (the DI lines use Wilder smoothing). Returns
        (di_plus, di_minus, gap, gap_prev) where gap = di_plus - di_minus:
          sign  -> direction (DI+ ahead = bullish control),
          |gap| -> conviction (wide = strong move, tangled/near-0 = chop),
          gap vs gap_prev -> widening (expanding) or narrowing.
        Returns (None, None, None, None) until there is enough history. Shared so any
        strategy can use it as a trend-setter or a chop filter. Same maths live and in
        backtest (completed bars only, no look-ahead)."""
        p = int(period)
        if p < 2:
            return (None, None, None, None)
        bars = ctx.bars_at(tf, max(p * 6, 60))
        if not bars or len(bars) < p * 2 + 2:
            return (None, None, None, None)
        n = len(bars)
        str_ = sp = sn = 0.0
        gaps = []
        for i in range(1, n):
            up = bars[i]["high"] - bars[i - 1]["high"]
            dn = bars[i - 1]["low"] - bars[i]["low"]
            pdm = up if (up > dn and up > 0) else 0.0
            ndm = dn if (dn > up and dn > 0) else 0.0
            tr = max(bars[i]["high"] - bars[i]["low"],
                     abs(bars[i]["high"] - bars[i - 1]["close"]),
                     abs(bars[i]["low"] - bars[i - 1]["close"]))
            str_ = str_ - str_ / p + tr
            sp = sp - sp / p + pdm
            sn = sn - sn / p + ndm
            if str_ > 0:
                gaps.append(sp / str_ * 100 - sn / str_ * 100)
            else:
                gaps.append(0.0)
        dip = (sp / str_ * 100) if str_ > 0 else 0.0
        dim = (sn / str_ * 100) if str_ > 0 else 0.0
        gap = gaps[-1]
        gap_prev = gaps[-2] if len(gaps) >= 2 else gaps[-1]
        return (dip, dim, gap, gap_prev)

    def _dmi_adx(self, ctx, tf="M5", period=14):
        """ADX per the pasted BeikabuOyaji DMI = SMA of DX over `period` (NOT Wilder;
        the base's _adx_value is Wilder). Uses the same Wilder DI maths as `_dmi`, so
        it matches the ADX line the user charts. Returns the latest ADX or None until
        there is enough history. Shared helper for an 'ADX > N' regime gate."""
        p = int(period)
        if p < 2:
            return None
        bars = ctx.bars_at(tf, max(p * 8, 80))
        if not bars or len(bars) < p * 3:
            return None
        str_ = sp = sn = 0.0
        dxs = []
        for i in range(1, len(bars)):
            up = bars[i]["high"] - bars[i - 1]["high"]
            dn = bars[i - 1]["low"] - bars[i]["low"]
            pdm = up if (up > dn and up > 0) else 0.0
            ndm = dn if (dn > up and dn > 0) else 0.0
            tr = max(bars[i]["high"] - bars[i]["low"],
                     abs(bars[i]["high"] - bars[i - 1]["close"]),
                     abs(bars[i]["low"] - bars[i - 1]["close"]))
            str_ = str_ - str_ / p + tr
            sp = sp - sp / p + pdm
            sn = sn - sn / p + ndm
            if str_ > 0:
                dip = sp / str_ * 100; dim = sn / str_ * 100; s = dip + dim
                dxs.append(abs(dip - dim) / s * 100 if s > 0 else 0.0)
            else:
                dxs.append(0.0)
        if len(dxs) < p:
            return None
        return sum(dxs[-p:]) / p

    def _dmi_gaps(self, ctx, tf="M5", period=14, n=4):
        """The last `n` DMI gap values (DI+ - DI-, Wilder) on completed `tf` bars,
        oldest->newest, for SLOPE / turn detection (gap rising = DI+ pulling up =
        bullish momentum; gap falling = bearish). Returns None until enough history.
        Shared so a strategy can read 'which DI line is going up' over a lookback."""
        p = int(period)
        if p < 2:
            return None
        bars = ctx.bars_at(tf, max(p * 6, 60) + n)
        if not bars or len(bars) < p * 2 + 2:
            return None
        str_ = sp = sn = 0.0
        gaps = []
        for i in range(1, len(bars)):
            up = bars[i]["high"] - bars[i - 1]["high"]
            dn = bars[i - 1]["low"] - bars[i]["low"]
            pdm = up if (up > dn and up > 0) else 0.0
            ndm = dn if (dn > up and dn > 0) else 0.0
            tr = max(bars[i]["high"] - bars[i]["low"],
                     abs(bars[i]["high"] - bars[i - 1]["close"]),
                     abs(bars[i]["low"] - bars[i - 1]["close"]))
            str_ = str_ - str_ / p + tr
            sp = sp - sp / p + pdm
            sn = sn - sn / p + ndm
            gaps.append((sp / str_ * 100 - sn / str_ * 100) if str_ > 0 else 0.0)
        return gaps[-n:] if len(gaps) >= n else None

    @staticmethod
    def _dmi_gap_from_bars(bars, period=14):
        """DI+/DI-/gap (Wilder-smoothed — the SAME maths as _dmi) computed over a
        GIVEN list of OHLC bars (oldest->newest), returning (di_plus, di_minus, gap)
        for the LAST bar in the list, or (None, None, None) if there aren't enough
        bars. Pass LIVE bars (incl. the still-forming one) for an intrabar read that
        matches the chart, or completed bars for a stable one. gap = DI+ - DI-
        (>0 = green line on top = bullish control; the sign flips on a line cross).
        Shared so a chart-faithful strategy can read 'which DI line is on top' on
        whatever bar set it chooses."""
        p = int(period)
        if p < 2 or not bars or len(bars) < p * 2 + 2:
            return (None, None, None)
        str_ = sp = sn = 0.0
        for i in range(1, len(bars)):
            up = bars[i]["high"] - bars[i - 1]["high"]
            dn = bars[i - 1]["low"] - bars[i]["low"]
            pdm = up if (up > dn and up > 0) else 0.0
            ndm = dn if (dn > up and dn > 0) else 0.0
            tr = max(bars[i]["high"] - bars[i]["low"],
                     abs(bars[i]["high"] - bars[i - 1]["close"]),
                     abs(bars[i]["low"] - bars[i - 1]["close"]))
            str_ = str_ - str_ / p + tr
            sp = sp - sp / p + pdm
            sn = sn - sn / p + ndm
        if str_ <= 0:
            return (0.0, 0.0, 0.0)
        dip = sp / str_ * 100
        dim = sn / str_ * 100
        return (dip, dim, dip - dim)

    @staticmethod
    def _atr_from_bars(bars, period=14):
        """Wilder ATR (PRICE units) from a list of OHLC bar dicts (oldest->newest).
        None until there are enough bars. Shared helper for ATR-sized stops."""
        p = int(period)
        if not bars or len(bars) < p + 1:
            return None
        trs = []
        for i in range(1, len(bars)):
            h = bars[i]["high"]; l = bars[i]["low"]; pc = bars[i - 1]["close"]
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        atr = sum(trs[:p]) / p
        for tr in trs[p:]:
            atr = (atr * (p - 1) + tr) / p
        return atr

    def _breakout_prob(self, ctx, tf="M5", perc=1.0, levels=5, lookback=2000):
        """Breakout-probability tool (Zeiierman's "Breakout Probability") on completed `tf` bars.
        Given the LAST candle's colour, returns the historical odds that the NEXT candle's high
        reaches prev_high + i·perc% and its low reaches prev_low - i·perc%, for levels i=0..levels-1,
        over the last `lookback` bars. Shared like _dmi so any strategy can use it as a bias filter.
        Returns the dict from compute_breakout_prob (keys: up[], dn[], bias, profitability, …) or
        None until there are enough bars. completed bars only -> faithful live and in backtest."""
        from .breakout_prob import compute_breakout_prob
        bars = ctx.bars_at(tf, int(lookback))
        if not bars or len(bars) < 3:
            return None
        return compute_breakout_prob(bars, perc=float(perc), levels=int(levels))

    @classmethod
    def active_filters(cls):
        """Human-readable list of the shared entry filters this strategy applies,
        for the dashboard's per-strategy display. (Reflects the configured filter;
        the live ADX_FILTER_ENABLED switch can still turn ADX off fleet-wide.)"""
        out = []
        if getattr(cls, "entries_on_new_bar_only", False):
            out.append(f"Entries: {cls.entry_bar_tf} bar close only")
        thr = getattr(cls, "adx_min", 0) or 0
        if thr and thr > 0:
            out.append(f"ADX({int(cls.adx_period)})≥{thr:g} on {cls.adx_tf}")
        if getattr(cls, "macd_filter", False):
            out.append(f"MACD({int(cls.macd_fast)},{int(cls.macd_slow)},"
                       f"{int(cls.macd_signal)}) dir on {cls.macd_tf}")
        return out
