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


class Strategy:
    """Base class. Subclass and implement evaluate()."""
    key = "base"
    name = "Base"
    description = "Base strategy (do nothing)."

    def __init__(self, config):
        self.config = config

    def signal(self, ctx):
        """Direction a NEW basket would open right now ('BUY'/'SELL'/None).

        Used only for the dashboard's 'trend' display. None = would not open.
        """
        return None

    def evaluate(self, ctx):
        """Return a Decision for this tick. Must be implemented by subclasses."""
        raise NotImplementedError
