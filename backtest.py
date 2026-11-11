"""
backtest.py — replay a strategy over historical bars pulled from MT5.

Because strategies are decoupled from execution (they take a Context and return
a Decision), the SAME strategy logic can be driven by historical data instead of
live ticks. A simulated broker fills orders at the bar price +/- spread and
charges commission, and per-round accounting mirrors the live engine so the
recorded trades line up with the dashboard's format.

BE HONEST ABOUT THE LIMITS (shown in the UI too):
  * Bar-close granularity: decisions are evaluated once per bar (e.g. per M1),
    not on every tick, so an intra-bar target/stop touch can be missed. Results
    are APPROXIMATE and tend to be OPTIMISTIC vs live (perfect fills, fixed
    spread, no slippage/requotes).
  * pullback_scalp is NOT supported — it calls MT5 directly, bypassing Context.
  * Indicators only use bars up to the current one (no look-ahead bias).
"""

import datetime

import config
from strategies import get_strategy, Context, Decision


_TF_SEC = {"M1": 60, "M5": 300, "M15": 900}


class _SimMT5:
    """Stand-in for mt5_client: computes indicators from historical bars only."""

    def __init__(self, bars, base_tf="M1"):
        self._bars = bars
        self._closes = [b["close"] for b in bars]
        self.i = 0                     # index of the current bar
        self._ema_cache = {}           # period -> full EMA series (computed once)
        # base timeframe of the fetched bars, for multi-timeframe aggregation
        self._base_sec = _TF_SEC.get(base_tf, 60)
        self._tf_cache = {}            # (tf_sec, i) -> completed higher-tf bars

    def moving_average(self, symbol, period, shift=0):
        end = self.i - shift + 1       # inclusive of the current bar i
        start = end - period
        if start < 0 or end <= 0:
            return None
        window = self._closes[start:end]
        if len(window) < period:
            return None
        return sum(window) / len(window)

    def range_ratio(self, symbol, period):
        # latest bar (i) range vs the average range of the prior `period` bars
        if self.i < period:
            return None
        window = self._bars[self.i - period:self.i + 1]   # period+1 bars ending at i
        ranges = [b["high"] - b["low"] for b in window]
        latest = ranges[-1]
        prior = ranges[:-1]
        avg = sum(prior) / len(prior) if prior else 0.0
        if avg <= 0:
            return None
        return latest / avg

    def atr(self, symbol, period):
        # Average True Range over the `period` bars ending at bar i (no look-ahead).
        if self.i < period:
            return None
        trs = []
        for k in range(self.i - period + 1, self.i + 1):
            h = self._bars[k]["high"]; l = self._bars[k]["low"]
            pc = self._bars[k - 1]["close"]
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        return sum(trs) / len(trs) if trs else None

    def efficiency_ratio(self, symbol, period):
        # Kaufman ER over the last `period` closes ending at bar i (no look-ahead).
        if self.i < period:
            return None
        window = self._closes[self.i - period:self.i + 1]   # period+1 closes
        net = abs(window[-1] - window[0])
        vol = sum(abs(window[k] - window[k - 1]) for k in range(1, len(window)))
        if vol <= 0:
            return None
        return net / vol

    def _ema_series(self, period):
        """Full-length EMA series (None until seeded at index period-1). Computed
        once per period and cached, so per-bar lookups stay O(1) over long runs."""
        closes = self._closes
        n = len(closes)
        out = [None] * n
        if n < period:
            return out
        k = 2.0 / (period + 1)
        val = sum(closes[:period]) / period      # seed = SMA of the first `period`
        out[period - 1] = val
        for idx in range(period, n):
            val = closes[idx] * k + val * (1.0 - k)
            out[idx] = val
        return out

    def ema(self, symbol, period, shift=0):
        # EMA at bar (i - shift), using only closes up to that bar (no look-ahead).
        series = self._ema_cache.get(period)
        if series is None:
            series = self._ema_series(period)
            self._ema_cache[period] = series
        idx = self.i - shift
        if idx < 0 or idx >= len(series):
            return None
        return series[idx]

    def last_closed_close(self, symbol, shift=0):
        # In a bar-close backtest the bar being acted on (i) IS the latest closed
        # candle, so shift=0 -> close[i]. Mirrors the live 'last completed candle'.
        idx = self.i - shift
        if idx < 0 or idx >= len(self._closes):
            return None
        return self._closes[idx]

    # ---- multi-timeframe support (for 5m-bias / 1m-trigger strategies) ----
    def _agg_completed(self, tf_sec):
        """Aggregate base bars [0..i] into COMPLETED higher-timeframe candles by
        timestamp bucket (bucket = time // tf_sec). The bucket containing the
        current bar i is EXCLUDED (still forming), so there is no look-ahead.
        Memoized per (tf_sec, i). Returns a list oldest->newest."""
        key = (tf_sec, self.i)
        cached = self._tf_cache.get(key)
        if cached is not None:
            return cached
        cur_bucket = int(self._bars[self.i]["time"]) // tf_sec
        agg = []
        last_key = None
        for j in range(self.i + 1):
            b = self._bars[j]
            bk = int(b["time"]) // tf_sec
            if bk == cur_bucket:
                break                      # reached the forming bucket; stop
            if bk != last_key:
                agg.append({"time": bk * tf_sec, "open": b["open"],
                            "high": b["high"], "low": b["low"], "close": b["close"]})
                last_key = bk
            else:
                a = agg[-1]
                if b["high"] > a["high"]:
                    a["high"] = b["high"]
                if b["low"] < a["low"]:
                    a["low"] = b["low"]
                a["close"] = b["close"]
        self._tf_cache[key] = agg
        return agg

    def ema_at(self, symbol, period, timeframe, shift=0):
        tf_sec = _TF_SEC.get(timeframe)
        if tf_sec is None:
            return None
        if tf_sec == self._base_sec:
            return self.ema(symbol, period, shift)     # native: bar i = last closed
        if tf_sec < self._base_sec:
            return None                                # can't synthesize finer bars
        bars = self._agg_completed(tf_sec)
        closes = [b["close"] for b in bars]
        if len(closes) < period:
            return None
        k = 2.0 / (period + 1)
        val = sum(closes[:period]) / period
        vals = [None] * (period - 1) + [val]
        for c in closes[period:]:
            val = c * k + val * (1.0 - k)
            vals.append(val)
        idx = len(vals) - 1 - shift
        if idx < 0 or idx >= len(vals) or vals[idx] is None:
            return None
        return vals[idx]

    def closed_bar_at(self, symbol, timeframe, shift=0):
        tf_sec = _TF_SEC.get(timeframe)
        if tf_sec is None:
            return None
        if tf_sec == self._base_sec:
            idx = self.i - shift                       # native: bar i = last closed
            if idx < 0 or idx >= len(self._bars):
                return None
            b = self._bars[idx]
            return {"time": b["time"], "open": b["open"], "high": b["high"],
                    "low": b["low"], "close": b["close"]}
        if tf_sec < self._base_sec:
            return None
        bars = self._agg_completed(tf_sec)
        idx = len(bars) - 1 - shift
        if idx < 0 or idx >= len(bars):
            return None
        return dict(bars[idx])

    def atr_at(self, symbol, period, timeframe):
        tf_sec = _TF_SEC.get(timeframe)
        if tf_sec is None:
            return None
        if tf_sec == self._base_sec:
            return self.atr(symbol, period)
        if tf_sec < self._base_sec:
            return None
        bars = self._agg_completed(tf_sec)
        if len(bars) < period + 1:
            return None
        trs = []
        for k in range(len(bars) - period, len(bars)):
            h = bars[k]["high"]; l = bars[k]["low"]; pc = bars[k - 1]["close"]
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        return sum(trs) / len(trs) if trs else None

    def recent_bars_at(self, symbol, timeframe, n):
        tf_sec = _TF_SEC.get(timeframe)
        if tf_sec is None:
            return None
        if tf_sec == self._base_sec:
            lo = max(0, self.i - n + 1)                # bar i = last completed
            return [dict(self._bars[j]) for j in range(lo, self.i + 1)]
        if tf_sec < self._base_sec:
            return None
        bars = self._agg_completed(tf_sec)
        return [dict(b) for b in bars[-n:]] if bars else None

    def rsi_at(self, symbol, period, timeframe):
        tf_sec = _TF_SEC.get(timeframe)
        if tf_sec is None:
            return None
        if tf_sec == self._base_sec:
            closes = [b["close"] for b in self._bars[:self.i + 1]]
        elif tf_sec < self._base_sec:
            return None
        else:
            closes = [b["close"] for b in self._agg_completed(tf_sec)]
        if len(closes) < period + 1:
            return None
        deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
        ag = sum(d for d in deltas[:period] if d > 0) / period
        al = sum(-d for d in deltas[:period] if d < 0) / period
        for d in deltas[period:]:
            ag = (ag * (period - 1) + (d if d > 0 else 0.0)) / period
            al = (al * (period - 1) + (-d if d < 0 else 0.0)) / period
        if al == 0:
            return 100.0
        return 100.0 - 100.0 / (1.0 + ag / al)



class _Tick:
    __slots__ = ("bid", "ask", "time")

    def __init__(self, bid, ask, t):
        self.bid = bid
        self.ask = ask
        self.time = t


class _Pos:
    __slots__ = ("ticket", "identifier", "type", "price_open", "volume",
                 "profit", "swap")


class _Broker:
    """Fills at bar price +/- half-spread; commission is $ per 0.01 lot round-trip."""

    def __init__(self, contract, spread, commission):
        self.contract = contract
        self.spread = spread
        self.commission = commission
        self.positions = []
        self._next = 1
        self.bid = self.ask = 0.0

    def mark(self, close):
        self.bid = close - self.spread / 2.0
        self.ask = close + self.spread / 2.0
        for p in self.positions:
            if p.type == 0:                       # BUY
                p.profit = (self.bid - p.price_open) * p.volume * self.contract
            else:                                 # SELL
                p.profit = (p.price_open - self.ask) * p.volume * self.contract
            p.swap = 0.0

    def open(self, direction, volume):
        p = _Pos()
        p.ticket = p.identifier = self._next
        self._next += 1
        p.type = 0 if direction == "BUY" else 1
        p.price_open = self.ask if direction == "BUY" else self.bid
        p.volume = volume
        p.profit = 0.0
        p.swap = 0.0
        self.positions.append(p)
        return p

    def close(self, p):
        cash = p.profit - self.commission * (p.volume / 0.01)
        self.positions.remove(p)
        return cash

    def close_all(self):
        return sum(self.close(p) for p in list(self.positions))


def simulate(strategy, bars, contract, spread, commission, symbol, warmup,
             timeframe="M1"):
    """Replay `bars` through `strategy`. Returns a list of closed-round records."""
    sim = _SimMT5(bars, timeframe)
    broker = _Broker(contract, spread, commission)
    strategy.log = lambda _m: None      # strategies never log during a backtest

    # Universal dashboard overrides (0 = each strategy's own default), same as live.
    _pt = float(getattr(config, "BASKET_PROFIT_TARGET", 0) or 0)
    _base_t = getattr(type(strategy), "profit_target", None)
    _tgt = _pt if _pt > 0 else _base_t
    if _tgt is not None:
        strategy.profit_target = _tgt
    _bb = int(getattr(config, "BASKET_BURST", 0) or 0)
    try:
        _maxt = int(strategy._p("max_trades", "MAX_TRADES"))
    except Exception:
        _maxt = 1
    _burst = min(_bb, _maxt) if _bb > 0 else 1   # >0 opens that many at once; 0 = 1/cycle

    trades = []
    prev_mid = None
    r_realized = 0.0
    r_opened = 0
    r_core = None
    r_hedged = False
    r_start = None
    last_action = None

    def _record(total, closed_t, reason):
        opened_t = r_start if r_start is not None else closed_t
        trades.append(dict(
            strategy=strategy.key, symbol=symbol,
            side=r_core or "UNKNOWN", orders=r_opened,
            opened=datetime.datetime.utcfromtimestamp(opened_t).strftime("%Y-%m-%d %H:%M:%S"),
            closed=datetime.datetime.utcfromtimestamp(closed_t).strftime("%Y-%m-%d %H:%M:%S"),
            duration_sec=int(closed_t - opened_t),
            pnl=round(total, 2), outcome="win" if total >= 0 else "loss",
            reason=reason, hedged=r_hedged))

    for i in range(warmup, len(bars)):
        sim.i = i
        b = bars[i]
        broker.mark(b["close"])
        mid = b["close"]
        positions = broker.positions
        pnl = sum(p.profit for p in positions)
        basket_dir = ("BUY" if positions and positions[0].type == 0
                      else ("SELL" if positions else None))
        ctx = Context(symbol, _Tick(broker.bid, broker.ask, b["time"]), positions,
                      pnl, basket_dir, sim, config, realized=r_realized,
                      last_action_price=last_action, prev_mid=prev_mid)
        prev_mid = mid

        d = strategy.decide(ctx)   # evaluate() + shared ADX entry filter
        k = d.kind

        if k == Decision.OPEN and not positions:
            for _ in range(_burst):            # burst-open N legs at once (override), else 1
                broker.open(d.direction, d.lot or config.LOT)
            r_opened, r_core, r_hedged = _burst, d.direction, False
            r_start, r_realized, last_action = b["time"], 0.0, mid
        elif k == Decision.ADD and positions:
            if _bb > 0 and len(positions) >= _bb:
                pass                           # universal leg cap: no trickle beyond _bb
            else:
                broker.open(d.direction, d.lot or config.LOT)
                r_opened += 1
                if r_core and d.direction != r_core:
                    r_hedged = True
                last_action = mid
        elif k == Decision.CLOSE_ONE:
            tks = getattr(d, "tickets", None) or ([d.ticket] if d.ticket is not None else [])
            for tk in tks:
                p = next((x for x in positions if x.ticket == tk), None)
                if p is not None:
                    r_realized += broker.close(p)
                    last_action = mid
        elif k == Decision.CLOSE and (positions or r_opened):
            total = r_realized + broker.close_all()
            _record(total, b["time"], d.reason)
            r_realized = r_opened = 0
            r_core = r_start = last_action = None
            r_hedged = False

    if broker.positions:                # close whatever is open at the end of data
        total = r_realized + broker.close_all()
        _record(total, bars[-1]["time"], "end-of-data")
    return trades


def fetch_bars(symbol, timeframe, count):
    """Pull the most recent `count` bars for `symbol` from MT5 (weekend-safe)."""
    import MetaTrader5 as mt5
    tfmap = {"M1": mt5.TIMEFRAME_M1, "M5": mt5.TIMEFRAME_M5, "M15": mt5.TIMEFRAME_M15}
    if timeframe not in tfmap:
        raise ValueError(f"unsupported timeframe: {timeframe}")
    _path = getattr(config, "TERMINAL_PATH", "") or ""
    _ok = mt5.initialize(path=_path) if _path else mt5.initialize()
    if not _ok:
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()} "
                           "(is the terminal open and logged in?)")
    name = symbol
    if mt5.symbol_info(symbol) is None:               # Exness suffix, e.g. XAUUSDm
        cands = [s.name for s in (mt5.symbols_get() or [])
                 if s.name.upper().startswith(symbol.upper())]
        if not cands:
            raise RuntimeError(f"no symbol matching {symbol!r} on this account")
        name = min(cands, key=len)
    mt5.symbol_select(name, True)
    info = mt5.symbol_info(name)
    contract = float(info.trade_contract_size) if info else 100.0
    def_spread = (info.spread * info.point) if info else 0.0
    rates = mt5.copy_rates_from_pos(name, tfmap[timeframe], 0, int(count))
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"no history returned for {name}: {mt5.last_error()}")
    bars = [dict(time=int(r["time"]), open=float(r["open"]), high=float(r["high"]),
                 low=float(r["low"]), close=float(r["close"])) for r in rates]
    return bars, contract, name, def_spread


# Strategy knobs the Backtest tab may override per-run WITHOUT touching live
# config: name -> caster. A "nullable" caster maps blank/"none"/"off" to None so
# a filter/stop can be turned off for the run. These are applied to the strategy
# INSTANCE only (the backtest's own copy), never persisted.
def _cast_num(x):
    return float(x)

def _cast_int(x):
    return int(float(x))

def _cast_nullable(x):
    s = str(x).strip().lower()
    return None if s in ("", "none", "off", "null") else float(x)

_OVERRIDABLE = {
    "trend_ma_period": _cast_int,
    "trend_ema_period": _cast_int,        # EMA200 strategy: EMA trend length in bars
    "reentry_pullback": _cast_nullable,   # EMA200 strategy: $ pullback before same-side re-entry (off = 0)
    "entry_buffer": _cast_num,            # basket scalp: min $ past the MA before opening (0 = at the cross)
    "max_stretch": _cast_num,             # basket scalp: max $ past the MA before opening (0 = no cap)
    "confirm_checks": _cast_int,          # basket scalp: consecutive trend-agree checks before opening
    "recovery_trigger": _cast_num,        # recovery: floating $ loss that starts re-adding legs
    "recovery_add": _cast_int,            # recovery: legs added per burst
    "recovery_step": _cast_num,           # recovery: extra $ drawdown before the next burst
    "recovery_legs": _cast_int,           # layered: legs per recovery sub-basket
    "recovery_target": _cast_num,         # layered: +$ to close a recovery scalp
    "parked_target": _cast_num,           # layered: +$ the parked group must recover to
    "bias_ema_fast": _cast_int,           # ema-pullback: fast EMA on the bias timeframe
    "bias_ema_slow": _cast_int,           # ema-pullback: slow EMA on the bias timeframe
    "entry_ema": _cast_int,               # ema-pullback: EMA the 1m pullback reclaims
    "trail_floor": _cast_num,             # ema-pullback: min profit locked once reached
    "stretch_atr": _cast_num,             # ema-pullback: max ATRs from the bias EMA (0 = off)
    "atr_period": _cast_int,              # ema-pullback: ATR period on the bias timeframe
    "max_total_trades": _cast_int,        # recovery: hard cap on total legs
    "max_trades": _cast_int,
    "range_period": _cast_int,
    "trail_start": _cast_nullable,        # trend_ride trailing arm (None = off)
    "trail_giveback": _cast_num,
    "trail_arm": _cast_num,               # v13 grid trailing arm
    "max_entry_range_ratio": _cast_nullable,  # spike filter (None = off)
    "min_er": _cast_nullable,             # Trend Ride ER trend-quality gate (0/off = disabled)
    "er_period": _cast_int,               # ER lookback in bars
    "grid_step": _cast_num,
    "lot_step": _cast_num,                # grid progressive-lot increment per level
    "basket_stop": _cast_num,
    "hard_stop": _cast_nullable,
}


def _apply_overrides(strat, overrides):
    """Set whitelisted numeric attrs on the strategy instance. Only keys the
    strategy actually defines are applied; unknown/blank keys are ignored.
    Returns the dict of what was actually applied (for echoing back to the UI)."""
    applied = {}
    for key, raw in (overrides or {}).items():
        if key not in _OVERRIDABLE or raw in (None, ""):
            continue
        if not hasattr(strat, key):
            continue
        try:
            val = _OVERRIDABLE[key](raw)
        except (TypeError, ValueError):
            continue
        setattr(strat, key, val)
        applied[key] = val
    return applied


def run_backtest(strategy_key, symbol, timeframe, count, spread=None,
                 commission=0.0, overrides=None):
    """Fetch history, replay the strategy, and return stats + trades.

    `overrides` (optional) tunes strategy knobs for THIS run only (see
    _OVERRIDABLE) so the Backtest tab can sweep e.g. trend_ma_period / trail_start
    without changing the live config or the shipped strategy defaults.
    """
    import store
    if strategy_key == "pullback_scalp":
        raise ValueError("pullback_scalp cannot be backtested (it calls MT5 directly)")
    strat = get_strategy(strategy_key, config)
    applied = _apply_overrides(strat, overrides)
    bars, contract, name, def_spread = fetch_bars(symbol, timeframe, count)
    sp = def_spread if spread in (None, "") else float(spread)
    period = int(getattr(strat, "trend_ma_period", None) or config.TREND_MA_PERIOD)
    # EMA strategies need enough bars to seed the EMA before the first decision.
    ema_need = 0
    if hasattr(strat, "trend_ema_period"):
        ema_need = int(getattr(strat, "trend_ema_period", None)
                       or getattr(config, "TREND_EMA_PERIOD", 200)) + 1
    need = max(period + int(getattr(config, "TREND_SLOPE_LOOKBACK", 3)) + 2,
               int(getattr(strat, "range_period", 0)) + 1,
               ema_need)
    warmup = min(len(bars) - 1, need)
    trades = simulate(strat, bars, contract, sp, float(commission or 0.0), name,
                      warmup, timeframe)
    return {
        "strategy": strategy_key, "symbol": name, "timeframe": timeframe,
        "bars": len(bars),
        "from": datetime.datetime.utcfromtimestamp(bars[0]["time"]).strftime("%Y-%m-%d %H:%M"),
        "to": datetime.datetime.utcfromtimestamp(bars[-1]["time"]).strftime("%Y-%m-%d %H:%M"),
        "spread": round(sp, 5), "commission": float(commission or 0.0),
        "contract": contract,
        "overrides": applied,
        "stats": store.compute_stats(trades),
        "trades": trades,
    }
