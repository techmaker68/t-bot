"""
mt5_client.py — a thin, well-commented wrapper around the MetaTrader5 package.

Everything that talks to the terminal lives here, so bot.py can stay readable
and focused on strategy. Each function does ONE small job.
"""

import time
import MetaTrader5 as mt5

import config


# Map the friendly timeframe string in config.py to the MT5 constant.
_TIMEFRAMES = {
    "M1": mt5.TIMEFRAME_M1,
    "M3": mt5.TIMEFRAME_M3,
    "M5": mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
}


def connect():
    """Attach to the MT5 terminal. Returns account info or exits.

    If config.TERMINAL_PATH is set (multi-instance: one terminal per account),
    we attach to THAT specific terminal so each bot instance drives its own
    account. Empty -> attach to whatever terminal is already running (the normal
    single-instance behaviour)."""
    path = getattr(config, "TERMINAL_PATH", "") or ""
    ok = mt5.initialize(path=path) if path else mt5.initialize()
    if not ok:
        where = f" (terminal: {path})" if path else ""
        raise SystemExit(f"MT5 initialize() failed: {mt5.last_error()}.{where} "
                         f"Is the MetaTrader 5 terminal open and logged in?")

    acc = mt5.account_info()
    if acc is None:
        raise SystemExit(f"Could not read account info: {mt5.last_error()}")

    # Demo vs real guard. Exness demo accounts report trade_mode == DEMO.
    is_demo = acc.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO
    if not is_demo and not config.ALLOW_LIVE_ACCOUNT:
        mt5.shutdown()
        raise SystemExit("REFUSING TO RUN: this is a LIVE account and "
                         "ALLOW_LIVE_ACCOUNT is False in config.py. "
                         "Test on demo first.")
    return acc, is_demo


def resolve_symbol():
    """Return a usable symbol, handling Exness suffixes (e.g. BTCUSD -> BTCUSDm).

    Matches whatever is in config.SYMBOL, so this works for gold, crypto, etc.
    """
    wanted = config.SYMBOL.upper()

    # Try the exact configured name first.
    if mt5.symbol_info(config.SYMBOL) is not None:
        name = config.SYMBOL
    else:
        # Fall back: find a symbol whose name starts with the configured base
        # (so "BTCUSD" matches "BTCUSDm", "XAUUSD" matches "XAUUSDm"). Prefer the
        # shortest match to avoid grabbing pairs like BTCUSDT when we want BTCUSD.
        candidates = [s.name for s in (mt5.symbols_get() or [])
                      if s.name.upper().startswith(wanted)]
        if not candidates:
            raise SystemExit(f"No symbol matching '{config.SYMBOL}' on this account.")
        name = min(candidates, key=len)

    # Make sure it is visible / selected in Market Watch, or we cannot trade it.
    if not mt5.symbol_select(name, True):
        raise SystemExit(f"Failed to select symbol {name}: {mt5.last_error()}")
    return name


def get_tick(symbol):
    """Latest bid/ask for the symbol."""
    return mt5.symbol_info_tick(symbol)


def moving_average(symbol, period, shift=0):
    """Simple moving average of closes on config.TIMEFRAME.

    shift = 0  -> MA using the most recent `period` closed bars (current MA).
    shift = N  -> MA as it was N bars ago (used to measure the MA's slope).
    Returns float or None if not enough history.
    """
    tf = _TIMEFRAMES[config.TIMEFRAME]
    rates = mt5.copy_rates_from_pos(symbol, tf, shift, period)
    if rates is None or len(rates) < period:
        return None
    closes = [r["close"] for r in rates[-period:]]
    return sum(closes) / len(closes)


def ema(symbol, period, shift=0):
    """Exponential moving average of closes on config.TIMEFRAME, using COMPLETED
    bars only (starts at the last closed bar, i.e. skips the still-forming one).

    shift = 0  -> EMA at the most recent CLOSED bar.
    shift = N  -> EMA as it was N closed bars ago (for slope, if ever needed).
    Seeded with an SMA of the oldest `period` closes, then iterated forward over
    ~5x period of history so it converges. Returns float or None if short history.
    """
    tf = _TIMEFRAMES[config.TIMEFRAME]
    lookback = period * 5
    rates = mt5.copy_rates_from_pos(symbol, tf, 1 + shift, lookback)  # 1 = skip forming bar
    if rates is None or len(rates) < period + 1:
        return None
    closes = [float(r["close"]) for r in rates]     # oldest -> newest (last = latest closed)
    k = 2.0 / (period + 1)
    ema_val = sum(closes[:period]) / period          # seed = SMA of the oldest `period`
    for c in closes[period:]:
        ema_val = c * k + ema_val * (1.0 - k)
    return ema_val


def last_closed_close(symbol, shift=0):
    """Close of the last COMPLETED bar on config.TIMEFRAME (shift>0 = older bars).

    Skips the still-forming bar, so a 'candle closed above/below X' rule is stable
    within the current candle instead of flipping on every tick.
    """
    tf = _TIMEFRAMES[config.TIMEFRAME]
    rates = mt5.copy_rates_from_pos(symbol, tf, 1 + shift, 1)   # 1 = skip forming bar
    if rates is None or len(rates) < 1:
        return None
    return float(rates[-1]["close"])


def ema_at(symbol, period, timeframe, shift=0):
    """EMA of closes on an EXPLICIT timeframe (e.g. 'M5' for a higher-TF bias,
    'M1' for a trigger), COMPLETED bars only. Same math as ema() but the timeframe
    is a parameter instead of config.TIMEFRAME. Returns float or None.

    Additive helper for multi-timeframe strategies; nothing else calls it, so it
    cannot change existing single-timeframe behaviour."""
    tf = _TIMEFRAMES.get(timeframe)
    if tf is None:
        return None
    lookback = period * 5
    rates = mt5.copy_rates_from_pos(symbol, tf, 1 + shift, lookback)  # 1 = skip forming bar
    if rates is None or len(rates) < period + 1:
        return None
    closes = [float(r["close"]) for r in rates]
    k = 2.0 / (period + 1)
    ema_val = sum(closes[:period]) / period
    for c in closes[period:]:
        ema_val = c * k + ema_val * (1.0 - k)
    return ema_val


def closed_bar_at(symbol, timeframe, shift=0):
    """OHLC of the last COMPLETED bar on an EXPLICIT timeframe (shift>0 = older),
    skipping the still-forming bar. Returns dict(open, high, low, close) or None.
    Additive helper for multi-timeframe strategies."""
    tf = _TIMEFRAMES.get(timeframe)
    if tf is None:
        return None
    rates = mt5.copy_rates_from_pos(symbol, tf, 1 + shift, 1)   # 1 = skip forming bar
    if rates is None or len(rates) < 1:
        return None
    r = rates[-1]
    return {"time": int(r["time"]), "open": float(r["open"]), "high": float(r["high"]),
            "low": float(r["low"]), "close": float(r["close"])}


def atr_at(symbol, period, timeframe):
    """Average True Range over `period` COMPLETED bars on an EXPLICIT timeframe
    (e.g. 'M5'). Like atr() but the timeframe is a parameter. Returns float or None.
    Additive helper for multi-timeframe strategies."""
    tf = _TIMEFRAMES.get(timeframe)
    if tf is None:
        return None
    rates = mt5.copy_rates_from_pos(symbol, tf, 1, period + 1)   # skip forming; need prev close
    if rates is None or len(rates) < period + 1:
        return None
    trs = []
    for k in range(1, len(rates)):
        h = float(rates[k]["high"]); l = float(rates[k]["low"])
        pc = float(rates[k - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / len(trs) if trs else None


def recent_bars_at(symbol, timeframe, n):
    """The last `n` COMPLETED bars on an EXPLICIT timeframe (skipping the forming
    bar), oldest->newest, each a dict(time, open, high, low, close). For strategies
    that need a window of bars (e.g. support/resistance levels). None if unavailable.
    Additive helper; nothing else calls it."""
    tf = _TIMEFRAMES.get(timeframe)
    if tf is None:
        return None
    rates = mt5.copy_rates_from_pos(symbol, tf, 1, n)   # 1 = skip forming bar
    if rates is None or len(rates) < 1:
        return None
    return [{"time": int(r["time"]), "open": float(r["open"]), "high": float(r["high"]),
             "low": float(r["low"]), "close": float(r["close"])} for r in rates]


def live_bars_at(symbol, timeframe, n):
    """The last `n` bars INCLUDING the still-forming bar (MT5 index 0), oldest->
    newest, each a dict(time, open, high, low, close). Unlike recent_bars_at (which
    skips the forming bar), the LAST bar here REPAINTS on every tick — use this when
    a strategy must react INTRABAR, exactly like a live chart indicator, instead of
    waiting for the bar to close. None if unavailable. Additive helper; nothing else
    calls it, so it cannot change any existing (completed-bar) behaviour."""
    tf = _TIMEFRAMES.get(timeframe)
    if tf is None:
        return None
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, n)   # 0 = INCLUDE the forming bar
    if rates is None or len(rates) < 1:
        return None
    return [{"time": int(r["time"]), "open": float(r["open"]), "high": float(r["high"]),
             "low": float(r["low"]), "close": float(r["close"])} for r in rates]


def rsi_at(symbol, period, timeframe):
    """Wilder's RSI(`period`) on an EXPLICIT timeframe, COMPLETED bars only. Returns
    0..100 or None. ~<30 = oversold (down-move exhausted), ~>70 = overbought.
    Additive helper for strategies; nothing else calls it."""
    tf = _TIMEFRAMES.get(timeframe)
    if tf is None:
        return None
    rates = mt5.copy_rates_from_pos(symbol, tf, 1, period * 5 + 1)   # skip forming bar
    if rates is None or len(rates) < period + 1:
        return None
    closes = [float(r["close"]) for r in rates]
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    ag = sum(d for d in deltas[:period] if d > 0) / period
    al = sum(-d for d in deltas[:period] if d < 0) / period
    for d in deltas[period:]:                                       # Wilder smoothing
        ag = (ag * (period - 1) + (d if d > 0 else 0.0)) / period
        al = (al * (period - 1) + (-d if d < 0 else 0.0)) / period
    if al == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + ag / al)


def atr(symbol, period):
    """Average True Range over the last `period` COMPLETED bars on config.TIMEFRAME.

    True Range of a bar = max(high-low, |high-prev_close|, |low-prev_close|), so it
    captures gaps too. ATR = the average of those — a volatility gauge in PRICE
    units. Returns float or None if there isn't enough history.
    """
    tf = _TIMEFRAMES[config.TIMEFRAME]
    rates = mt5.copy_rates_from_pos(symbol, tf, 1, period + 1)   # skip forming bar; need prev close
    if rates is None or len(rates) < period + 1:
        return None
    trs = []
    for k in range(1, len(rates)):
        h = float(rates[k]["high"]); l = float(rates[k]["low"])
        pc = float(rates[k - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / len(trs) if trs else None


def range_ratio(symbol, period):
    """Latest candle's high-low range divided by the average range of the prior
    `period` bars on config.TIMEFRAME. >1 means the current candle is unusually
    large (a spike / news bar). Returns None if there isn't enough history.
    """
    tf = _TIMEFRAMES[config.TIMEFRAME]
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, period + 1)
    if rates is None or len(rates) < period + 1:
        return None
    ranges = [float(r["high"]) - float(r["low"]) for r in rates]
    latest = ranges[-1]
    prior = ranges[:-1]
    avg = sum(prior) / len(prior) if prior else 0.0
    if avg <= 0:
        return None
    return latest / avg


def efficiency_ratio(symbol, period):
    """Kaufman Efficiency Ratio over the last `period` closed bars on
    config.TIMEFRAME: |close[-1] - close[-1-period]| / sum(|bar-to-bar moves|).
    ~1 = clean directional move (trend); ~0 = choppy back-and-forth (range).
    Returns None if there isn't enough history.
    """
    tf = _TIMEFRAMES[config.TIMEFRAME]
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, period + 1)
    if rates is None or len(rates) < period + 1:
        return None
    closes = [float(r["close"]) for r in rates]
    net = abs(closes[-1] - closes[0])
    vol = sum(abs(closes[i] - closes[i - 1]) for i in range(1, len(closes)))
    if vol <= 0:
        return None
    return net / vol


def our_positions(symbol):
    """All open positions on this symbol that WE opened (matched by magic)."""
    positions = mt5.positions_get(symbol=symbol)
    if positions is None:
        raise RuntimeError(f"positions_get failed: {mt5.last_error()}")
    return [p for p in positions if p.magic == config.MAGIC]


def basket_profit(positions):
    """Combined floating P&L of the basket (profit + swap for each position).

    NOTE: broker commission (charged at open on raw accounts) is NOT included by
    MT5 in position.profit. If you use a commission account, tune PROFIT_TARGET a
    little higher to cover it.
    """
    return sum(p.profit + p.swap for p in positions)


def account_balance():
    """Current REALIZED account balance in the account currency, or None if it
    can't be read (not connected / backtest). Read-only — never trades. Balance
    excludes floating P&L, so when the basket is flat balance == equity."""
    try:
        acc = mt5.account_info()
        return float(acc.balance) if acc is not None else None
    except Exception:
        return None


def _filling_mode(symbol):
    """Pick an order filling mode the broker/symbol actually supports."""
    info = mt5.symbol_info(symbol)
    # filling_mode is a bitmask of allowed modes; prefer IOC, then FOK.
    if info is not None and info.filling_mode & 1:      # SYMBOL_FILLING_FOK = 1
        return mt5.ORDER_FILLING_FOK
    if info is not None and info.filling_mode & 2:      # SYMBOL_FILLING_IOC = 2
        return mt5.ORDER_FILLING_IOC
    return mt5.ORDER_FILLING_RETURN


def open_trade(symbol, direction, lot=None):
    """Open one market trade. direction is 'BUY'/'SELL'. lot defaults to config.LOT.

    Returns the order_send result.
    """
    tick = get_tick(symbol)
    if tick is None:
        return None

    volume = config.LOT if lot is None else lot

    if direction == "BUY":
        order_type = mt5.ORDER_TYPE_BUY
        price = tick.ask
    else:
        order_type = mt5.ORDER_TYPE_SELL
        price = tick.bid

    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": volume,
        "type": order_type,
        "price": price,
        "deviation": config.DEVIATION,
        "magic": config.MAGIC,
        "comment": config.COMMENT,
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": _filling_mode(symbol),
    }
    return mt5.order_send(request)


def close_position(position):
    """Close a single open position by sending the opposite market deal."""
    tick = get_tick(position.symbol)
    if tick is None:
        return None

    if position.type == mt5.POSITION_TYPE_BUY:
        order_type = mt5.ORDER_TYPE_SELL
        price = tick.bid
    else:
        order_type = mt5.ORDER_TYPE_BUY
        price = tick.ask

    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": position.symbol,
        "volume": position.volume,
        "type": order_type,
        "position": position.ticket,
        "price": price,
        "deviation": config.DEVIATION,
        "magic": config.MAGIC,
        "comment": config.COMMENT + "-close",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": _filling_mode(position.symbol),
    }
    return mt5.order_send(request)


def close_all(positions):
    """Close every position in the basket. Returns count successfully closed."""
    closed = 0
    for p in positions:
        result = close_position(p)
        if result is not None and result.retcode == mt5.TRADE_RETCODE_DONE:
            closed += 1
    return closed


def is_connected():
    """True if the terminal link is alive (account info readable)."""
    try:
        return mt5.account_info() is not None
    except Exception:
        return False


def reconnect():
    """Tear down and re-establish the terminal link. Returns True on success."""
    try:
        mt5.shutdown()
    except Exception:
        pass
    try:
        return bool(mt5.initialize())
    except Exception:
        return False


def ensure_symbol(name):
    """Re-select the symbol in Market Watch (needed after a reconnect)."""
    try:
        return mt5.symbol_select(name, True)
    except Exception:
        return False


def shutdown():
    mt5.shutdown()
