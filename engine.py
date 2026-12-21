"""
engine.py — the trading loop as a reusable, controllable engine.

Both the command-line runner (bot.py) and the web dashboard (dashboard.py) drive
this same class, so the strategy logic lives in exactly one place.

The engine:
  * logs through a callback (console, or the dashboard's log buffer),
  * exposes a live `status` dict the UI can read every second,
  * stops cleanly when its `stop_event` is set (the kill switch).
"""

import os
import json
import time
import datetime
import threading

import MetaTrader5 as mt5

import config
import mt5_client as mt5c
import store
import strategies
from strategies import Context, Decision

# Pakistan Standard Time (UTC+5). Trade timestamps are recorded in PKT so the
# dashboard's "Closed" column reads in PKT no matter what timezone the VPS is set to
# (consistent with the PKT daily reset).
_PKT = datetime.timezone(datetime.timedelta(hours=5))


class TradingEngine:
    def __init__(self, log_fn=None):
        # Where log lines go. Default: print to console.
        self._log_fn = log_fn or (lambda m: print(m, flush=True))
        self.stop_event = threading.Event()

        # The active strategy (decides open/add/close; engine does the rest).
        self.strategy = strategies.get_strategy(config.STRATEGY, config)
        self.strategy.log = self.log
        self._position_ids = set()
        self._deal_totals = {}
        self._closing_reason = None
        self._history_ready = True
        # Effective tunables (strategy overrides win over config defaults).
        self._eff = (self.strategy.params()
                     if hasattr(self.strategy, "params") else {})

        # Basket lifecycle tracking (for recording each closed round).
        self._round_start = None      # datetime the current basket first opened
        self._round_realized = 0.0    # profit banked mid-round (harvested hedges)
        self._round_opened = 0         # count of trades opened this round
        # Max Adverse / Favourable Excursion of the OPEN basket (total floating $,
        # incl. banked): how far it ever went AGAINST (worst, most negative) and FOR
        # (best) us before it closed. Useful with no stop to see how deep it dug.
        self._round_worst = 0.0
        self._round_best = 0.0
        self._last_action_price = None  # price of last open / harvest (for spacing)
        self._round_core_dir = None    # direction of the round's first trade
        self._round_hedged = False     # did this round ever open an opposite trade?
        self._prev_mid = None          # mid price from the previous loop (direction)
        self._basket_closed_at = None  # time.time() the last basket finished (new-basket delay)

        # -- market-closed guard (weekend / holiday / feed outage) ------------
        # When the market is closed the terminal keeps returning the LAST tick
        # UNCHANGED (so 'tick is None' never fires) — the quote just stops moving.
        # We detect that by the quote not changing for MARKET_STALE_SECONDS, timed
        # on the LOCAL monotonic clock (timezone-proof), and also back off after a
        # broker "market closed" (retcode 10018) rejection. While closed we attempt
        # NO orders (none could fill) and log once; everything resumes when quotes flow.
        self._last_tick_sig = None                  # (tick.time, bid, ask) of last quote
        self._last_tick_change = time.monotonic()   # local time the quote last changed
        self._mkt_closed = False                    # detected-closed latch (log-once)
        self._order_backoff_until = 0.0             # monotonic time to skip orders until

        # -- daily P&L limits (per instance; see config.DAILY_*) --------------
        self._daily_realized = 0.0     # REALIZED P&L since the last PKT reset
        self._daily_done = False       # True once the day's target/loss limit is hit
        self._daily_period = None      # current PKT trading-day key (for reset detection)

        # -- manual overrides / commands (set from the dashboard) ------------
        # These sit ON TOP of the strategy: when unset, nothing changes.
        self._ctl_lock = threading.Lock()
        self._trend_override = None     # None = auto | 'BUY' | 'SELL'
        self._price_range = None        # None = auto | (low, high) entry band
        self._paused = False            # True = don't open NEW orders; manage/close existing
        self._commands = []             # queued ('open','BUY'/'SELL') / ('close',)
        # Live basket-stop control (set from the dashboard/overview, applied next
        # loop WITHOUT a restart). Needed because the basket-scalp strategies
        # hard-code basket_stop as a class attribute, so the Config-tab BASKET_STOP
        # is ignored for them. Modes:
        #   "default" -> use the strategy's built-in $ stop
        #   "dollar"  -> custom $ P&L stop (self._stop_dollar)
        #   "price"   -> close when the market PRICE reaches self._stop_price on the
        #                LOSING side of the basket (an engine-level stop; the $ stop
        #                is disabled while this mode is active)
        #   "off"     -> NO stop at all (no catastrophe cap)
        # Startup basket-stop mode (config-driven; the dashboard can change it live).
        # "off" by owner's choice = no bot-side stop until set otherwise.
        self._stop_mode = ("off" if str(getattr(config, "BASKET_STOP_DEFAULT_MODE",
                                                 "default")).lower() == "off"
                           else "default")
        self._stop_dollar = None        # custom $ stop for "dollar" mode
        self._stop_price = None         # price level for "price" mode
        self._basket_stop_default = getattr(self.strategy, "basket_stop", None)
        # Price KILL SWITCH: when the market reaches _kill_price, STOP the whole
        # engine (close everything, no reopen) — distinct from the basket price
        # stop, which only closes the current basket and keeps running. Direction
        # (_kill_side: 'above'/'below') is auto-detected from the market at arm
        # time; None = disarmed. In-memory (disarms on restart).
        self._kill_price = None
        self._kill_side = None
        self._stop_reason = None        # reason carried into the close-on-stop

        # Live snapshot the UI polls. Updated every loop.
        self.status = {
            "running": False,
            "connected": False,
            "account": None,
            "is_demo": None,
            "server": None,
            "currency": "USD",
            "balance": None,
            "equity": None,
            "symbol": None,
            "dry_run": config.DRY_RUN,
            "bid": None,
            "ask": None,
            "spread": None,
            "trend": None,
            "basket_count": 0,
            "basket_pnl": 0.0,
            "basket_worst": 0.0,          # worst floating $ this basket reached (MAE)
            "basket_best": 0.0,           # best floating $ this basket reached (MFE)
            "basket_direction": None,
            "basket_open_ts": None,       # epoch secs the current basket first opened (None = flat)
            "last_action": "idle",
            "trend_override": None,       # None = auto (manual trend from UI)
            "price_range": None,          # None = auto (manual entry band from UI)
            "paused": False,              # True = not opening new orders (UI PAUSE)
            "basket_stop_mode": "default",   # default | dollar | price | off
            "basket_stop": getattr(self.strategy, "basket_stop", None),  # effective $ stop
            "basket_stop_off": False,     # True = basket stop DISABLED (no cap)
            "basket_stop_price": None,    # price level when mode == price
            "basket_stop_price_armed": None,  # True/False = price level is on the losing side
            "basket_stop_default": self._basket_stop_default,  # strategy's built-in stop
            "basket_stop_overridden": False,  # True = not using the strategy default
            "kill_price": None,           # armed price kill switch (None = disarmed)
            "kill_side": None,            # 'above' | 'below' = which way price reaches it
            "stats": store.compute_stats(store.load_trades()),
            "strategy": {"key": self.strategy.key, "name": self.strategy.name,
                         "description": self.strategy.description},
            "strategy_ui": {},            # optional per-strategy UI state (e.g. recovery split)
            "config": self._config_snapshot(),
        }

    def _config_snapshot(self):
        """The effective tunables shown on the UI, recomputed live so a Config-tab
        edit is reflected immediately. Strategy overrides still win over config."""
        eff = (self.strategy.params() if hasattr(self.strategy, "params") else {})
        self._eff = eff
        return {
            "LOT": eff.get("LOT", config.LOT),
            # These show the ACTIVE STRATEGY's effective values
            # (a strategy may override the config defaults, e.g. a -$5 stop).
            "MAX_TRADES": eff.get("MAX_TRADES", config.MAX_TRADES),
            "GRID_STEP": eff.get("GRID_STEP", config.GRID_STEP),
            "PROFIT_TARGET": eff.get("PROFIT_TARGET", config.PROFIT_TARGET),
            "BASKET_STOP": (None if isinstance(eff.get("BASKET_STOP"), (int, float))
                            and eff.get("BASKET_STOP") <= -1e14
                            else eff.get("BASKET_STOP", config.BASKET_STOP)),
            "TREND_MA_PERIOD": eff.get("TREND_MA_PERIOD", config.TREND_MA_PERIOD),
            "TREND_EMA_PERIOD": eff.get("TREND_EMA_PERIOD", config.TREND_EMA_PERIOD),
            "REENTRY_PULLBACK": eff.get("REENTRY_PULLBACK", config.REENTRY_PULLBACK),
            "TRAIL_START": eff.get("TRAIL_START", config.TRAIL_START),
            "TRAIL_GIVEBACK": eff.get("TRAIL_GIVEBACK", config.TRAIL_GIVEBACK),
            "TIMEFRAME": config.TIMEFRAME,
            "SYMBOL": config.SYMBOL,
            "LOOP_SECONDS": config.LOOP_SECONDS,
        }

    # -- logging ------------------------------------------------------------
    def log(self, msg):
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        self._log_fn(f"[{stamp}] {msg}")

    # -- helpers ------------------------------------------------------------
    def _basket_direction(self, positions):
        # Direction of the open basket (all trades share one side).
        return "BUY" if positions[0].type == mt5.POSITION_TYPE_BUY else "SELL"

    # -- manual control surface (thread-safe; called from the dashboard) -----
    def set_trend_override(self, value):
        """Force new-basket direction: 'BUY'/'SELL', or anything else = auto."""
        v = value if value in ("BUY", "SELL") else None
        with self._ctl_lock:
            self._trend_override = v

    def set_price_range(self, low, high):
        """Only open NEW baskets while mid is in [low, high]. None,None = clear."""
        with self._ctl_lock:
            if low is None or high is None:
                self._price_range = None
            else:
                lo, hi = float(low), float(high)
                self._price_range = (min(lo, hi), max(lo, hi))

    def queue_command(self, kind, direction=None, count=1):
        """Queue a manual action executed on the next loop tick. For 'open',
        `count` opens that many same-side legs in ONE tick (a true burst)."""
        if kind not in ("open", "close", "recovery"):
            return
        d = direction if direction in ("BUY", "SELL") else None
        try:
            n = max(1, int(count))
        except (TypeError, ValueError):
            n = 1
        with self._ctl_lock:
            self._commands.append((kind, d, n))

    def set_paused(self, value):
        """Pause/resume opening NEW orders. While paused the engine keeps managing
        and closing any OPEN basket (target/stop still fire), but opens no new
        basket or grid leg. Does not touch existing positions."""
        with self._ctl_lock:
            self._paused = bool(value)

    def _read_paused(self):
        with self._ctl_lock:
            return self._paused

    def _pkt_day_key(self, now_utc=None):
        """Which 'trading day' we are in, with the boundary at DAILY_RESET_HOUR_PKT
        (Pakistan time, UTC+5) rather than midnight. Returns a date that advances
        exactly at the reset hour, so everything between two resets shares one key."""
        now_utc = now_utc or datetime.datetime.now(datetime.timezone.utc)
        reset_h = int(getattr(config, "DAILY_RESET_HOUR_PKT", 14) or 0)
        pkt = now_utc + datetime.timedelta(hours=5)          # PKT = UTC+5
        return (pkt - datetime.timedelta(hours=reset_h)).date()

    # -- daily-gate persistence (survives a restart within the same PKT day) --
    def _daily_state_path(self):
        ddir = getattr(config, "DATA_DIR", None) or "data"
        return os.path.join(ddir, "daily_state.json")

    def _save_daily_state(self):
        """Persist the day's realized P&L + done flag, keyed to the PKT trading day,
        so a mid-day RESTART resumes the same state instead of trading again."""
        try:
            os.makedirs(os.path.dirname(self._daily_state_path()), exist_ok=True)
            with open(self._daily_state_path(), "w", encoding="utf-8") as f:
                json.dump({"period": str(self._daily_period),
                           "realized": round(self._daily_realized, 2),
                           "done": bool(self._daily_done)}, f)
        except OSError:
            pass                                             # best-effort, never fatal

    def _load_daily_state(self, key):
        """Restore (realized, done) only if the saved state is for the CURRENT PKT
        trading day; otherwise start fresh (0.0, False)."""
        try:
            with open(self._daily_state_path(), encoding="utf-8") as f:
                st = json.load(f)
            if st.get("period") == str(key):
                return float(st.get("realized", 0.0) or 0.0), bool(st.get("done", False))
        except (OSError, ValueError):
            pass
        return 0.0, False

    def _update_daily_gate(self, now_utc=None):
        """Reset the daily realized counter at the PKT reset hour, then flip
        _daily_done when the profit target or (optional) loss limit is reached.
        Returns True while NEW baskets are blocked for the rest of the day."""
        key = self._pkt_day_key(now_utc)
        if self._daily_period != key:                        # entering a trading day
            first = self._daily_period is None
            self._daily_period = key
            if first:
                # STARTUP: restore today's state from disk so a mid-day restart keeps
                # the counter (and stays stopped if the limit was already hit).
                self._daily_realized, self._daily_done = self._load_daily_state(key)
                if self._daily_realized or self._daily_done:
                    self.log(f"Daily state restored: realized {self._daily_realized:+.2f}, "
                             f"done={self._daily_done} (since "
                             f"{int(getattr(config,'DAILY_RESET_HOUR_PKT',14))}:00 PKT).")
            else:                                            # a real reset crossed the hour
                self.log(f"Daily reset ({int(getattr(config,'DAILY_RESET_HOUR_PKT',14))}:00 "
                         f"PKT): prior day realized {self._daily_realized:+.2f}; resuming.")
                self._daily_realized = 0.0
                self._daily_done = False
            self._save_daily_state()
        tgt = float(getattr(config, "DAILY_PROFIT_TARGET", 0) or 0)
        lim = float(getattr(config, "DAILY_LOSS_LIMIT", 0) or 0)
        if not self._daily_done:
            if tgt > 0 and self._daily_realized >= tgt:
                self._daily_done = True
                self._save_daily_state()
                self.log(f"DAILY PROFIT TARGET hit: {self._daily_realized:+.2f} >= "
                         f"{tgt:.2f} — no new baskets until {int(getattr(config,'DAILY_RESET_HOUR_PKT',14))}:00 PKT.")
            elif lim < 0 and self._daily_realized <= lim:
                self._daily_done = True
                self._save_daily_state()
                self.log(f"DAILY LOSS LIMIT hit: {self._daily_realized:+.2f} <= "
                         f"{lim:.2f} — no new baskets until {int(getattr(config,'DAILY_RESET_HOUR_PKT',14))}:00 PKT.")
        return self._daily_done

    def clear_data(self):
        """Clear this instance's stored trade history and reset the daily P&L gate,
        so the dashboard starts monitoring from zero. The current trades.json is
        BACKED UP first (data/backups/). Does NOT touch any open position or stop
        the engine — only the recorded history and the daily counter are reset.
        Returns {"cleared": <rounds removed>}."""
        with self._ctl_lock:
            n = store.clear_trades(backup=True)
            self._daily_realized = 0.0
            self._daily_done = False
            self._save_daily_state()
            self.status["stats"] = store.compute_stats([])
            self.log(f"Cleared all trade data & P&L ({n} rounds); daily gate reset. "
                     f"Monitoring fresh (open position, if any, left untouched).")
        return {"cleared": n}

    def set_basket_stop(self, mode, value=None):
        """Live-set the basket stop WITHOUT a restart (applies next loop). `mode`:
          "default"/"reset"/""   -> the strategy's built-in $ stop
          "dollar"/"usd"/"$"     -> custom $ P&L stop; `value` = the $ amount (e.g. -40)
          "price"/"range"/"level"-> PRICE-level stop; `value` = the price (e.g. 4100).
                                    Closes the basket when the market reaches `value`
                                    on the LOSING side; the $ stop is disabled.
          "off"/"none"/"remove"  -> NO stop at all (no catastrophe cap)."""
        m = str(mode or "").strip().lower()
        with self._ctl_lock:
            if m in ("", "default", "reset", "auto"):
                self._stop_mode = "default"
            elif m in ("off", "none", "remove", "disable", "disabled"):
                self._stop_mode = "off"
            elif m in ("dollar", "usd", "$", "hard"):
                try:
                    self._stop_dollar = float(value)
                    self._stop_mode = "dollar"
                except (TypeError, ValueError):
                    pass            # ignore garbage; keep the current setting
            elif m in ("price", "range", "level"):
                try:
                    self._stop_price = float(value)
                    self._stop_mode = "price"
                except (TypeError, ValueError):
                    pass

    def set_kill_price(self, price):
        """Arm/disarm the PRICE kill switch: when the market reaches `price`, the
        WHOLE engine stops (closes everything, no reopen). None/'' = disarm. The
        side (rise-to vs fall-to) is auto-detected from the current market now;
        if no price is known yet it is resolved on the first tick."""
        with self._ctl_lock:
            if price in (None, ""):
                self._kill_price = None
                self._kill_side = None
                self.status["kill_price"] = None
                self.status["kill_side"] = None
                return
            try:
                p = float(price)
            except (TypeError, ValueError):
                return
            bid = self.status.get("bid")
            ask = self.status.get("ask")
            mid = (bid + ask) / 2 if (bid is not None and ask is not None) else None
            self._kill_price = p
            self._kill_side = None if mid is None else ("below" if p < mid else "above")
            self.status["kill_price"] = p
            self.status["kill_side"] = self._kill_side

    def _kill_price_hit(self, tick):
        """True once the market has reached the armed kill level. Resolves the
        side lazily on the first tick if it was armed before any price was known."""
        with self._ctl_lock:
            p = self._kill_price
            side = self._kill_side
            if p is None:
                return False
            mid = (tick.bid + tick.ask) / 2
            if side is None:
                side = "below" if p < mid else "above"
                self._kill_side = side
                self.status["kill_side"] = side
            return (mid >= p) if side == "above" else (mid <= p)

    def _apply_basket_stop(self):
        """Push the active $ stop onto the strategy so evaluate() uses it this tick.
        In "price"/"off" mode the strategy's $ stop is set unreachable (the engine's
        price check, or nothing, handles the exit instead)."""
        with self._ctl_lock:
            m = self._stop_mode
            if m == "default":
                self.strategy.basket_stop = self._basket_stop_default
            elif m == "dollar":
                self.strategy.basket_stop = self._stop_dollar
            else:                                  # price | off -> no $ stop
                self.strategy.basket_stop = -1e15
        # Universal profit-target override: config.BASKET_PROFIT_TARGET (>0) forces the
        # basket target for ANY strategy; 0 restores the strategy's own class default.
        # Pushed each cycle (like the stop above) so evaluate() uses it immediately.
        pt = getattr(config, "BASKET_PROFIT_TARGET", 0) or 0
        try:
            pt = float(pt)
        except (TypeError, ValueError):
            pt = 0.0
        base_t = getattr(type(self.strategy), "profit_target", None)
        tgt = pt if pt > 0 else base_t
        if tgt is not None:
            self.strategy.profit_target = tgt
        # Universal basket STOP-LOSS override: config.BASKET_STOP_LOSS (<0) forces the
        # combined-$ basket stop for ANY strategy, OVERRIDING the stop-control mode set
        # above (so it works even in "off"/"price" mode). 0 = OFF -> leave the mode-based
        # stop untouched. Pushed each cycle like the profit-target override.
        sl = getattr(config, "BASKET_STOP_LOSS", 0) or 0
        try:
            sl = float(sl)
        except (TypeError, ValueError):
            sl = 0.0
        if sl < 0:
            self.strategy.basket_stop = sl

    def _price_stop_hit(self, basket_dir, tick, positions):
        """True when mode == price and the market has reached the configured level
        on the LOSING side of the open basket. Guarded so a level set on the
        WINNING side (where the +$ target belongs) never triggers (no instant
        close): BUY stops below the avg entry, SELL stops above it."""
        with self._ctl_lock:
            if self._stop_mode != "price" or self._stop_price is None:
                return False
            p = self._stop_price
        entries = [getattr(pos, "price_open", None) for pos in positions]
        entries = [e for e in entries if e is not None]
        if not entries:
            return False
        avg = sum(entries) / len(entries)
        if basket_dir == "BUY":
            return p < avg and tick.bid <= p
        if basket_dir == "SELL":
            return p > avg and tick.ask >= p
        return False

    def _stop_status(self, basket_dir=None, positions=None):
        """Status fields describing the active basket stop (for the UI)."""
        with self._ctl_lock:
            m = self._stop_mode
            dollar = (self._basket_stop_default if m == "default"
                      else self._stop_dollar if m == "dollar" else None)
            price = self._stop_price if m == "price" else None
        # Universal basket stop-loss override (config.BASKET_STOP_LOSS < 0) wins over the
        # mode, so report it as the effective stop (else the UI would show the mode's value).
        sl = getattr(config, "BASKET_STOP_LOSS", 0) or 0
        try:
            sl = float(sl)
        except (TypeError, ValueError):
            sl = 0.0
        override = sl < 0
        if override:
            dollar = sl
            price = None
        armed = None
        if not override and m == "price" and price is not None and basket_dir and positions:
            entries = [getattr(p, "price_open", None) for p in positions]
            entries = [e for e in entries if e is not None]
            if entries:
                avg = sum(entries) / len(entries)
                armed = (price < avg) if basket_dir == "BUY" else (price > avg)
        return {
            "basket_stop_mode": ("dollar" if override else m),
            "basket_stop": dollar,
            "basket_stop_off": (False if override else (m == "off")),
            "basket_stop_price": price,
            "basket_stop_price_armed": armed,
            "basket_stop_default": self._basket_stop_default,
            "basket_stop_overridden": (True if override else (m != "default")),
        }

    def _read_trend_override(self):
        with self._ctl_lock:
            return self._trend_override

    def _read_price_range(self):
        with self._ctl_lock:
            return self._price_range

    def _next_command(self):
        with self._ctl_lock:
            return self._commands.pop(0) if self._commands else None

    def _new_basket_wait(self):
        """Seconds still to wait before a NEW basket may open (0 = clear now).

        A strategy may set `new_basket_delay` to override the global
        config.NEW_BASKET_DELAY_SEC for itself only (others are unaffected)."""
        delay = getattr(self.strategy, "new_basket_delay", None)
        if delay is None:
            delay = getattr(config, "NEW_BASKET_DELAY_SEC", 0) or 0
        if delay <= 0 or self._basket_closed_at is None:
            return 0.0
        remaining = delay - (time.time() - self._basket_closed_at)
        return remaining if remaining > 0 else 0.0

    def _run_command(self, cmd, symbol, positions, pnl):
        """Execute one manual command. Manual actions IGNORE the price range."""
        kind, direction, count = cmd[0], cmd[1], (cmd[2] if len(cmd) > 2 else 1)
        if kind == "close":
            if positions or self._position_ids:
                self._record_and_close(positions, pnl, "manual-close")
            else:
                self.status["last_action"] = "manual close: nothing open"
            return
        if kind == "open" and direction in ("BUY", "SELL"):
            tick = mt5c.get_tick(symbol)
            mid = (tick.bid + tick.ask) / 2 if tick is not None else None
            # `count` fixed base-lot market orders opened in THIS tick (a true
            # burst), joining the engine's current basket so the running strategy
            # manages them from here (it is NOT suspended).
            opened = 0
            for _ in range(max(1, int(count))):
                if not self._open(symbol, direction,
                                  f"MANUAL {direction} order", config.LOT):
                    break
                opened += 1
                self._round_opened += 1
                if self._round_core_dir is None:
                    self._round_core_dir = direction
                elif direction != self._round_core_dir:
                    self._round_hedged = True   # opposite the core = a hedge leg
            if opened and mid is not None:
                self._last_action_price = mid

    # -- main loop ----------------------------------------------------------
    def run(self):
        """Blocking loop. Runs until stop_event is set or a fatal error occurs."""
        try:
            acc, is_demo = mt5c.connect()
            symbol = mt5c.resolve_symbol()
            if (self.strategy.key == "hedge_breakeven"
                    and acc.margin_mode != mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING):
                raise SystemExit("Hedge Break-even requires a hedging account")
        except SystemExit as e:
            self.log(f"STARTUP FAILED: {e}")
            self.status["running"] = False
            return

        self.status.update({
            "running": True, "connected": True, "account": acc.login,
            "is_demo": is_demo, "server": acc.server, "currency": acc.currency,
            "balance": acc.balance, "equity": acc.equity, "symbol": symbol,
        })
        mode = "DRY-RUN (no real orders)" if config.DRY_RUN else "LIVE ORDERS"
        self.log(f"Connected. #{acc.login} [{'DEMO' if is_demo else 'REAL'}] "
                 f"bal={acc.balance} {acc.currency}. Symbol={symbol}. Mode={mode}.")

        try:
            while not self.stop_event.is_set():
                # External kill-switch file also stops us.
                if os.path.exists(config.KILL_SWITCH_FILE):
                    self.log("KILL SWITCH file found. Stopping.")
                    self.stop_event.set()
                    break

                # Every iteration is guarded: a transient error (MT5 hiccup,
                # dropped network, bad tick) is logged and we keep going — it
                # can NEVER kill the engine any more.
                try:
                    if not self._ensure_connected(symbol):
                        break  # stop was requested while reconnecting
                    self._iterate(symbol)
                except Exception as e:
                    self.log(f"Loop error (recovering, not stopping): {e!r}")
                    self.status["last_action"] = "error - recovering"
                    self.status["connected"] = mt5c.is_connected()

                self._sleep()

            # Loop ended (kill switch / stop). Close & record any open basket
            # while we are still connected, so the round is not lost.
            if not config.DRY_RUN and mt5c.is_connected():
                try:
                    positions = mt5c.our_positions(symbol)
                    if positions or self._position_ids:
                        pnl = mt5c.basket_profit(positions)
                        self._record_and_close(positions, pnl,
                                               self._stop_reason or "manual-stop")
                        if self._closing_reason is not None:
                            self.log("STOPPED WITH PENDING CLOSURE/ACCOUNTING: "
                                     "check MT5 positions and history; restart recovery "
                                     "is not implemented.")
                except Exception as e:
                    self.log(f"Close-on-stop error: {e!r}")

        finally:
            self.status["running"] = False
            mt5c.shutdown()
            self.log("Disconnected from MT5. Engine stopped.")
            # KILL switch / stop -> snapshot the trade history to data/backups/
            # so it is preserved for later analysis even if trades.json is reset.
            try:
                path = store.backup_trades("kill")
                if path:
                    self.log(f"Trade history backed up to backups/"
                             f"{os.path.basename(path)}")
            except Exception as e:
                self.log(f"Backup on stop failed (non-fatal): {e!r}")

    def _ensure_connected(self, symbol):
        """Return True when connected; auto-reconnect if the link dropped.

        Returns False only if a stop was requested while trying to reconnect.
        This is the network-resilience the owner asked for: a dropped MT5/
        network link is retried (with backoff) instead of stopping the bot.
        """
        if mt5c.is_connected():
            if not self.status.get("connected"):
                self.status["connected"] = True
                self.log("MT5 connection is back.")
            return True

        self.status["connected"] = False
        self.status["last_action"] = "reconnecting..."
        self.log("MT5 connection lost. Attempting to reconnect...")
        attempt = 0
        while not self.stop_event.is_set():
            attempt += 1
            if mt5c.reconnect() and mt5c.is_connected():
                mt5c.ensure_symbol(symbol)
                self.status["connected"] = True
                self.log(f"Reconnected to MT5 after {attempt} attempt(s).")
                return True
            wait = min(30, 3 * attempt)      # backoff, capped at 30s
            self.log(f"Reconnect attempt {attempt} failed. Retrying in {wait}s...")
            end = time.time() + wait
            while time.time() < end and not self.stop_event.is_set():
                time.sleep(0.2)
        return False

    def _track_market(self, tick):
        """Detect a CLOSED market by watching the live quote for changes. On a
        closed market (weekend/holiday) the terminal keeps returning the LAST tick
        unchanged, so 'tick is None' never fires — the quote simply stops moving.
        Timed on the local monotonic clock (timezone-proof). Logs once on close and
        once on reopen."""
        sig = (getattr(tick, "time", None), tick.bid, tick.ask)
        now = time.monotonic()
        if sig != self._last_tick_sig:
            self._last_tick_sig = sig
            self._last_tick_change = now
            if self._mkt_closed:
                self.log("Market reopened (quotes flowing) — resuming.")
                self.status["last_action"] = "market reopened"
                self._mkt_closed = False
        else:
            stale = float(getattr(config, "MARKET_STALE_SECONDS", 120) or 0)
            if stale and not self._mkt_closed and (now - self._last_tick_change) > stale:
                self.log("Market appears CLOSED (quotes frozen) — standing down; "
                         "no orders until quotes resume.")
                self._mkt_closed = True

    def _market_open(self):
        """False when the market is detected closed (frozen quotes) OR we are inside
        a post-rejection backoff window. New orders are skipped while this is False."""
        if self._mkt_closed:
            return False
        if time.monotonic() < self._order_backoff_until:
            return False
        return True

    def _iterate(self, symbol):
        """One decision cycle. The active STRATEGY decides; the engine executes."""
        tick = mt5c.get_tick(symbol)
        if tick is None:
            self.log("No tick (market closed?). Waiting...")
            self.status["last_action"] = "no tick"
            return
        self._track_market(tick)   # weekend/closed detection (quote-freeze + backoff)

        # PRICE KILL SWITCH (highest priority): the market reached the armed level
        # -> stop the WHOLE engine. The run() loop then closes & records everything.
        if self._kill_price_hit(tick):
            self._stop_reason = "price-kill"
            self.log(f"PRICE KILL SWITCH hit (price reached {self._kill_price}). "
                     f"Stopping engine and closing all.")
            self.status["last_action"] = f"KILL SWITCH @ {self._kill_price}"
            self.stop_event.set()
            return

        positions = mt5c.our_positions(symbol)
        pnl = mt5c.basket_profit(positions)
        basket_dir = self._basket_direction(positions) if positions else None
        mid = (tick.bid + tick.ask) / 2

        # Position identifiers survive ticket changes inside this process.
        for position in positions:
            self._position_ids.add(position.identifier)
        self._history_ready = self._reconcile_deals(positions)

        if positions and self._round_start is None:
            self._round_start = datetime.datetime.now()
            self.status["basket_open_ts"] = self._round_start.timestamp()

        # Track the basket's worst/best floating total this round (MAE / MFE).
        if positions:
            cur_total = pnl + self._round_realized
            if cur_total < self._round_worst:
                self._round_worst = cur_total
            if cur_total > self._round_best:
                self._round_best = cur_total

        # A whole-basket close stays latched until flat and reconciled.
        if self._closing_reason is not None:
            self._record_and_close(positions, pnl, self._closing_reason)
            return
        if not positions and self._position_ids:
            self._record_and_close([], 0.0, "external-close")
            return

        # Manual command (buy/sell/close from the dashboard) acts THIS tick and
        # takes priority; the strategy resumes next tick with fresh state.
        cmd = self._next_command()
        if cmd is not None:
            if cmd[0] == "recovery":
                # Route a manual recovery-burst request THROUGH the strategy so it is
                # gated by the entry guards and the leg cap (not opened directly).
                fn = getattr(self.strategy, "request_recovery_burst", None)
                if fn is not None:
                    fn()
                # fall through to evaluate() so the strategy opens the burst itself
            else:
                self._run_command(cmd, symbol, positions, pnl)
                return

        trend_override = self._read_trend_override()
        price_range = self._read_price_range()
        paused = self._read_paused()
        daily_done = self._update_daily_gate()   # reset at PKT hour; set after target/limit
        # Push the active $ stop onto the strategy BEFORE evaluate() so the running
        # basket's stop is current this tick.
        self._apply_basket_stop()
        # PRICE-level stop (engine-level, takes priority): if the market reached the
        # configured level on the losing side, close the whole basket now.
        if positions and self._price_stop_hit(basket_dir, tick, positions):
            self._record_and_close(positions, pnl, "price-stop")
            return
        stopst = self._stop_status(basket_dir, positions)

        # Build the context (with banked profit + spacing anchor) and decide.
        ctx = Context(symbol, tick, positions, pnl, basket_dir, mt5c, config,
                      realized=self._round_realized,
                      last_action_price=self._last_action_price,
                      prev_mid=self._prev_mid,
                      trend_override=trend_override)
        self._prev_mid = mid      # remember for next loop's direction check
        try:
            signal = self.strategy.signal(ctx)  # display failure must not skip exits
        except Exception as exc:
            self.log(f"Trend display unavailable: {exc!r}")
            signal = None

        # refresh live account + market snapshot for the UI
        acc = mt5.account_info()
        self.status.update({
            "bid": tick.bid, "ask": tick.ask,
            "spread": round(tick.ask - tick.bid, 5),
            "basket_count": len(positions),
            "basket_pnl": round(pnl + self._round_realized, 2),  # total incl. banked
            "basket_worst": round(self._round_worst, 2) if positions else 0.0,
            "basket_best": round(self._round_best, 2) if positions else 0.0,
            "basket_direction": basket_dir,
            "basket_hedged": self._round_hedged,
            "trend": signal if signal else "FLAT",
            "trend_override": trend_override,
            "price_range": list(price_range) if price_range else None,
            "paused": paused,
            "kill_price": self._kill_price,      # armed price kill switch (None = off)
            "kill_side": self._kill_side,        # 'above' | 'below'
            # Daily P&L gate (per instance): realized since the PKT reset, limits, state.
            "daily_realized": round(self._daily_realized, 2),
            "daily_done": daily_done,
            "daily_target": float(getattr(config, "DAILY_PROFIT_TARGET", 0) or 0),
            "daily_loss_limit": float(getattr(config, "DAILY_LOSS_LIMIT", 0) or 0),
            "daily_reset_pkt": int(getattr(config, "DAILY_RESET_HOUR_PKT", 14) or 0),
            **stopst,                            # basket_stop_mode / _price / _off / ...
            "dry_run": config.DRY_RUN,          # live (Config tab may toggle it)
            "config": self._config_snapshot(),  # live effective tunables
        })
        if acc is not None:
            self.status.update({"balance": acc.balance, "equity": acc.equity})

        # Strategy-specific UI state (e.g. layered recovery: parked vs recovery
        # split). Optional; best-effort so a display bug never breaks trading.
        extra_fn = getattr(self.strategy, "ui_state", None)
        if extra_fn is not None:
            try:
                self.status["strategy_ui"] = extra_fn(ctx) or {}
            except Exception:
                self.status["strategy_ui"] = {}

        # Breakout Probability (Zeiierman) — a slow-moving historical stat; recompute only
        # when a NEW bar of its timeframe closes (cheap), stash for the dashboard. Best-effort.
        if bool(getattr(config, "BRKPROB_ENABLED", True)):
            try:
                btf = getattr(config, "BRKPROB_TF", None) or config.TIMEFRAME
                lb = ctx.bar_at(btf, 0)
                bt = lb.get("time") if lb else None
                if bt != getattr(self, "_brk_last_bar", None):
                    self._brk_last_bar = bt
                    bp = self.strategy._breakout_prob(
                        ctx, tf=btf,
                        perc=float(getattr(config, "BRKPROB_PERC", 1.0) or 1.0),
                        levels=int(getattr(config, "BRKPROB_LEVELS", 5) or 5),
                        lookback=int(getattr(config, "BRKPROB_LOOKBACK", 2000) or 2000))
                    if bp is not None:
                        self.status["breakout_prob"] = bp
            except Exception:
                pass

        # Execute the strategy's decision (decide() = evaluate() + shared ADX entry filter).
        decision = self.strategy.decide(ctx)
        if (not self._history_ready
                and decision.kind in (Decision.OPEN, Decision.ADD)):
            self.status["last_action"] = "waiting for deal reconciliation"
            return
        # MARKET CLOSED: quotes are frozen (weekend/holiday/feed outage) — no order
        # can fill, so don't attempt one. This stops the per-second retcode=10018
        # spam; holding/management continues and orders resume when quotes flow again.
        if (decision.kind in (Decision.OPEN, Decision.ADD, Decision.CLOSE,
                              Decision.CLOSE_ONE)
                and not self._market_open()):
            self.status["last_action"] = "market closed — holding"
            return
        # PAUSE: don't open NEW orders (new basket or grid leg). Exits (CLOSE /
        # CLOSE_ONE) and HOLD still run, so an open basket rides to target/stop.
        if paused and decision.kind in (Decision.OPEN, Decision.ADD):
            self.status["last_action"] = (
                "paused — holding, no new orders" if positions
                else "paused — no new baskets")
            return
        # DAILY LIMIT: once the day's target/loss limit is hit, open no NEW basket.
        # An ALREADY-OPEN basket keeps managing (ADD/CLOSE) so it finishes normally.
        if daily_done and decision.kind == Decision.OPEN:
            self.status["last_action"] = (
                f"daily limit reached ({self._daily_realized:+.2f}) — no new baskets "
                f"until {int(getattr(config, 'DAILY_RESET_HOUR_PKT', 14))}:00 PKT")
            return
        if decision.kind == Decision.CLOSE:
            self._record_and_close(positions, pnl, decision.reason)
        elif decision.kind == Decision.OPEN:
            # New-basket cool-off: wait NEW_BASKET_DELAY_SEC after a basket closes
            # before opening the next one. Manual buy/sell orders bypass this
            # (they run via _run_command, not this OPEN path).
            wait = self._new_basket_wait()
            if wait > 0:
                self.status["last_action"] = f"new-basket cool-off {wait:.1f}s"
                return
            # Manual price-range filter: only OPEN a new basket inside the band.
            # (Existing baskets keep being managed; grid adds are not gated.)
            if price_range is not None and not (
                    price_range[0] <= mid <= price_range[1]):
                self.status["last_action"] = (
                    f"outside price range "
                    f"{price_range[0]:.2f}-{price_range[1]:.2f}")
                return
            if not self._open(symbol, decision.direction, "open first trade", decision.lot):
                return
            self._round_opened += 1
            self._round_core_dir = decision.direction
            self._last_action_price = mid
            # BURST OPEN (opt-in): a strategy may set `burst_open` = N to open
            # several same-direction legs in THIS one cycle, so they appear at
            # once (video-style basket) instead of one per loop. Best-effort:
            # stop if a leg fails. Strategies without burst_open are unaffected.
            # Universal override: config.BASKET_BURST (>0) forces the leg count for
            # ANY strategy, capped at its max_trades; 0 = the strategy's own default.
            bb = int(getattr(config, "BASKET_BURST", 0) or 0)
            _own_grid = bool(getattr(self.strategy, "manages_own_grid", False))
            if bb > 0 and not _own_grid:        # strategies that manage their own grid are exempt
                try:
                    maxt = int(self.strategy._p("max_trades", "MAX_TRADES"))
                except Exception:
                    maxt = bb
                burst = min(bb, maxt)
            else:
                burst = int(getattr(self.strategy, "burst_open", 0) or 0)
            for i in range(max(0, burst - 1)):
                if not self._open(symbol, decision.direction,
                                  f"burst leg #{i + 2}", decision.lot):
                    break
                self._round_opened += 1
        elif decision.kind == Decision.ADD:
            # Universal override: config.BASKET_BURST (>0) caps the WHOLE basket at that
            # many legs for ANY strategy — the opening burst fills it and NO trickle-adds
            # grow it beyond that. 0 = the strategy's own cap (max_trades) is used.
            bb = int(getattr(config, "BASKET_BURST", 0) or 0)
            if (bb > 0 and len(positions) >= bb
                    and not getattr(self.strategy, "manages_own_grid", False)):
                self.status["last_action"] = f"basket at {bb}-leg cap"
                return
            # a trade opposite the core = a hedge -> mark the round as hedged
            is_hedge = (self._round_core_dir is not None
                        and decision.direction != self._round_core_dir)
            if not self._open(symbol, decision.direction,
                              f"{'add HEDGE' if is_hedge else 'add trade'} #{len(positions)+1}",
                              decision.lot):
                return
            self._round_opened += 1
            if is_hedge:
                self._round_hedged = True
            self._last_action_price = mid
            # BURST ADD (opt-in): a strategy may set Decision.add(..., burst=N) to
            # open several same-side legs in THIS one cycle (e.g. a recovery
            # sub-basket), so they appear together instead of one per loop. This
            # also avoids the per-loop count race that can over-fill. Best-effort.
            burst = int(getattr(decision, "burst", 0) or 0)
            extra = max(0, burst - 1)
            if bb > 0:                                   # honor the universal leg cap
                extra = max(0, min(extra, bb - len(positions) - 1))
            for i in range(extra):
                if not self._open(symbol, decision.direction,
                                  f"burst add #{len(positions)+2+i}", decision.lot):
                    break
                self._round_opened += 1
        elif decision.kind == Decision.CLOSE_ONE:
            # close_many: a set of tickets closed in ONE cycle (e.g. a recovery
            # group harvested at once), else a single ticket.
            tks = getattr(decision, "tickets", None)
            if tks:
                for tk in tks:
                    self._harvest_one(positions, tk, decision.note)
            else:
                self._harvest_one(positions, decision.ticket, decision.note)
            self._last_action_price = mid
        else:  # HOLD
            self.status["last_action"] = decision.note or "holding"

    # -- actions ------------------------------------------------------------
    def _open(self, symbol, direction, why, lot=None):
        vol = config.LOT if lot is None else lot
        prepare = getattr(self.strategy, "prepare_order", None)

        if prepare is None:
            # Existing strategies retain their original execution path.
            if config.DRY_RUN:
                self.log(
                    f"DRY-RUN: would {why} ({direction} {vol})."
                )
                self.status["last_action"] = f"DRY-RUN {why}"
                return False

            r = mt5c.open_trade(symbol, direction, vol)

        else:
            try:
                request = prepare(symbol, direction, vol)
            except Exception as exc:
                self.log(f"Entry skipped: {exc}")
                self.status["last_action"] = str(exc)
                return False

            if config.DRY_RUN:
                self.log(
                    f"DRY-RUN {direction}: "
                    f"SL={request['sl']} TP={request['tp']}"
                )
                self.status["last_action"] = (
                    "dry-run protected entry"
                )
                return False

            check = mt5.order_check(request)

            if check is None or check.retcode != 0:
                self.log(
                    f"Protected order check failed: {check}"
                )
                self.status["last_action"] = (
                    "order check rejected"
                )
                return False

            # If submission raises or times out, do not blindly resend.
            self.strategy._entry_blocked = True
            r = mt5.order_send(request)

            uncertain = (
                mt5.TRADE_RETCODE_TIMEOUT,
                mt5.TRADE_RETCODE_CONNECTION,
                mt5.TRADE_RETCODE_PLACED,
            )

            if r is None or r.retcode in uncertain:
                self.log(
                    f"Uncertain order outcome: {r}. "
                    "Check MT5 before restarting."
                )
                self.status["last_action"] = (
                    "uncertain order; entries blocked"
                )
                return False

            self.strategy._entry_blocked = False

            if r.retcode in (
                mt5.TRADE_RETCODE_DONE,
                mt5.TRADE_RETCODE_DONE_PARTIAL,
            ):
                # New position on a hedging account, starting flat.
                # Track immediately even if broker SL/TP closes it
                # before the next engine iteration.
                if r.order:
                    self._position_ids.add(r.order)
                    self._round_start = datetime.datetime.now()
                    self.status["basket_open_ts"] = self._round_start.timestamp()
                else:
                    self.strategy._entry_blocked = True

                self.log(
                    f"Protected entry: "
                    f"SL={request['sl']} TP={request['tp']}"
                )

        rc = getattr(r, "retcode", "n/a")

        # Market-closed rejection -> back off so we don't retry every loop (belt &
        # suspenders alongside the quote-freeze detection in _track_market).
        if rc == getattr(mt5, "TRADE_RETCODE_MARKET_CLOSED", 10018):
            self._order_backoff_until = time.monotonic() + float(
                getattr(config, "MARKET_CLOSED_BACKOFF_SECONDS", 60) or 0)

        self.log(
            f"{why}: {direction} {vol} -> retcode={rc}"
        )

        self.status["last_action"] = f"{why} (rc={rc})"

        return rc in (
            mt5.TRADE_RETCODE_DONE,
            mt5.TRADE_RETCODE_DONE_PARTIAL,
        )

    def _close_all(self, positions, why):
        self.log(f"{why}. Closing {len(positions)} trades.")
        if config.DRY_RUN:
            self.log("DRY-RUN: would close all here.")
            self.status["last_action"] = f"DRY-RUN {why}"
            return
        n = mt5c.close_all(positions)
        self.log(f"Closed {n}/{len(positions)} trades.")
        self.status["last_action"] = f"{why} - closed {n}"

    def _reconcile_deals(self, positions):
        """Recompute deal cash flows; never accumulate the same deal twice.

        Scope: hedging accounts, no INOUT deals, no restart reconstruction.
        Unknown/delayed history blocks additions and final recording, not exits.
        """
        live = {p.identifier: p.volume for p in positions}
        ready = True
        for identifier in self._position_ids:
            deals = mt5.history_deals_get(position=identifier)
            if not deals:
                ready = False
                continue
            deals = {d.ticket: d for d in deals}.values()
            if any(d.entry == mt5.DEAL_ENTRY_INOUT for d in deals):
                raise RuntimeError("Netting/reversal deals unsupported; use hedging account")
            incoming = sum(d.volume for d in deals if d.entry == mt5.DEAL_ENTRY_IN)
            outgoing = sum(d.volume for d in deals
                           if d.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_OUT_BY))
            expected = live.get(identifier, 0.0)
            if incoming <= 0 or abs(incoming - outgoing - expected) > 1e-8:
                ready = False
                continue
            cash = sum(d.profit + d.swap + d.commission + d.fee for d in deals)
            if self._deal_totals.get(identifier) != cash:
                self.log(f"DEALS RECONCILED position {identifier}: "
                         f"net cash {cash:+.2f}; remaining volume {expected:.2f}")
            self._deal_totals[identifier] = cash
        self._round_realized = sum(self._deal_totals.values())
        if not ready:
            self.status["last_action"] = "deal history pending; additions blocked"
        return ready

    def _harvest_one(self, positions, ticket, reason=None):
        pos = next((p for p in positions if p.ticket == ticket), None)
        if pos is None:
            return
        self._position_ids.add(pos.identifier)
        self.log(f"HEDGE CLOSE REQUEST #{ticket}: {reason}; "
                 f"floating snapshot {pos.profit + pos.swap:+.2f}")
        if config.DRY_RUN:
            self.log(f"DRY-RUN: would close #{ticket}; no cash booked")
            return
        result = mt5c.close_position(pos)
        rc = getattr(result, "retcode", None)
        self.log(f"HEDGE CLOSE RESULT #{ticket}: rc={rc}; "
                 f"deal={getattr(result, 'deal', None)}; "
                 f"comment={getattr(result, 'comment', '')}")
        # Actual history and the next position snapshot confirm execution.
        # Strategy keeps the close latched if rejected or partially filled.
        current = mt5c.our_positions(pos.symbol)
        self._history_ready = self._reconcile_deals(current)
        if not any(p.ticket == ticket for p in current):
            self.log(f"HEDGE POSITION GONE #{ticket}; "
                     f"history_ready={self._history_ready}")

    def _record_and_close(self, positions, pnl, reason):
        if config.DRY_RUN:
            self.log(f"DRY-RUN: would close basket ({reason}); no record written")
            return
        self._closing_reason = self._closing_reason or reason
        for p in positions:
            self._position_ids.add(p.identifier)
        if positions:
            self._close_all(positions, f"BASKET CLOSE {self._closing_reason}")
        current = mt5c.our_positions(self.status["symbol"])
        self._history_ready = self._reconcile_deals(current)
        if current or not self._history_ready:
            self.status["last_action"] = "basket closure/reconciliation pending"
            return

        # Record timestamps in PKT (UTC+5) regardless of the server's timezone, so
        # the dashboard shows PKT. astimezone() treats the naive now()/_round_start as
        # local time and converts; both are converted so the duration stays correct.
        opened = (self._round_start or datetime.datetime.now()).astimezone(_PKT)
        closed = datetime.datetime.now().astimezone(_PKT)
        total = self._round_realized
        record = {
            "symbol": self.status.get("symbol"),
            "strategy": self.strategy.key,
            "side": self._round_core_dir or "UNKNOWN",
            "orders": self._round_opened or len(self._position_ids),
            "opened": opened.strftime("%Y-%m-%d %H:%M:%S"),
            "closed": closed.strftime("%Y-%m-%d %H:%M:%S"),
            "duration_sec": int((closed - opened).total_seconds()),
            "pnl": round(total, 2),
            "outcome": "win" if total >= 0 else "loss",
            "reason": self._closing_reason,
            "hedged": self._round_hedged,
            # Max Adverse / Favourable Excursion: how far the basket went AGAINST
            # (worst floating $) and FOR (best) before it closed. With no stop this
            # shows how deep each basket actually dug.
            "worst_pnl": round(self._round_worst, 2),
            "best_pnl": round(self._round_best, 2),
            # Extra context for later analysis (equity curve / per-account).
            "account": self.status.get("account"),
            "equity_after": self.status.get("equity"),
        }
        # Retain the pending round if writing fails; do not open a new one.
        store.append_trade(record)
        self.log(f"Recorded reconciled round #{record.get('id', '?')}: {total:+.2f}")
        # Count this closed basket toward the instance's DAILY realized P&L (for the
        # daily profit-target / loss-limit gate), and persist so a restart keeps it.
        self._daily_realized += total
        self._save_daily_state()
        self._round_start = None
        self.status["basket_open_ts"] = None
        self._round_realized = 0.0
        self._round_opened = 0
        self._round_worst = 0.0
        self._round_best = 0.0
        self._last_action_price = None
        self._round_core_dir = None
        self._round_hedged = False
        self._position_ids.clear()
        self._deal_totals.clear()
        self._closing_reason = None
        self._basket_closed_at = time.time()   # start the new-basket cool-off
        self.status["stats"] = store.compute_stats(store.load_trades())

    def _sleep(self):
        # Sleep in small slices so the kill switch feels responsive.
        # OPTIONAL near-tick loop (OFF by default -> behaves exactly as before): when
        # FAST_LOOP_ENABLED, run the loop much faster for near-per-tick exits/opens.
        secs = config.LOOP_SECONDS
        try:
            if getattr(config, "FAST_LOOP_ENABLED", False):
                secs = max(0.02, min(1.0, float(getattr(config, "FAST_LOOP_SECONDS", 0.1) or 0.1)))
        except (TypeError, ValueError):
            pass
        slice_ = min(0.1, secs)
        end = time.time() + secs
        while time.time() < end and not self.stop_event.is_set():
            time.sleep(slice_)
