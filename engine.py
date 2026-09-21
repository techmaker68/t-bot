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
import time
import datetime
import threading

import MetaTrader5 as mt5

import config
import mt5_client as mt5c
import store
import strategies
from strategies import Context, Decision


class TradingEngine:
    def __init__(self, log_fn=None):
        # Where log lines go. Default: print to console.
        self._log_fn = log_fn or (lambda m: print(m, flush=True))
        self.stop_event = threading.Event()

        # The active strategy (decides open/add/close; engine does the rest).
        self.strategy = strategies.get_strategy(config.STRATEGY, config)
        # Effective tunables (strategy overrides win over config defaults).
        self._eff = (self.strategy.params()
                     if hasattr(self.strategy, "params") else {})

        # Basket lifecycle tracking (for recording each closed round).
        self._round_start = None      # datetime the current basket first opened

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
            "basket_direction": None,
            "last_action": "idle",
            "stats": store.compute_stats(store.load_trades()),
            "strategy": {"key": self.strategy.key, "name": self.strategy.name,
                         "description": self.strategy.description},
            "config": {
                "LOT": self._eff.get("LOT", config.LOT),
                # These four show the ACTIVE STRATEGY's effective values
                # (a strategy may override the config defaults, e.g. a -$5 stop).
                "MAX_TRADES": self._eff.get("MAX_TRADES", config.MAX_TRADES),
                "GRID_STEP": self._eff.get("GRID_STEP", config.GRID_STEP),
                "PROFIT_TARGET": self._eff.get("PROFIT_TARGET", config.PROFIT_TARGET),
                "BASKET_STOP": self._eff.get("BASKET_STOP", config.BASKET_STOP),
                "TREND_MA_PERIOD": config.TREND_MA_PERIOD,
                "TIMEFRAME": config.TIMEFRAME,
                "SYMBOL": config.SYMBOL,
                "LOOP_SECONDS": config.LOOP_SECONDS,
            },
        }

    # -- logging ------------------------------------------------------------
    def log(self, msg):
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        self._log_fn(f"[{stamp}] {msg}")

    # -- helpers ------------------------------------------------------------
    def _basket_direction(self, positions):
        # Direction of the open basket (all trades share one side).
        return "BUY" if positions[0].type == mt5.POSITION_TYPE_BUY else "SELL"

    # -- main loop ----------------------------------------------------------
    def run(self):
        """Blocking loop. Runs until stop_event is set or a fatal error occurs."""
        try:
            acc, is_demo = mt5c.connect()
            symbol = mt5c.resolve_symbol()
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
                    if positions:
                        pnl = mt5c.basket_profit(positions)
                        self._record_and_close(positions, pnl, "manual-stop")
                except Exception as e:
                    self.log(f"Close-on-stop error: {e!r}")

        finally:
            self.status["running"] = False
            mt5c.shutdown()
            self.log("Disconnected from MT5. Engine stopped.")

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

    def _iterate(self, symbol):
        """One decision cycle. The active STRATEGY decides; the engine executes."""
        tick = mt5c.get_tick(symbol)
        if tick is None:
            self.log("No tick (market closed?). Waiting...")
            self.status["last_action"] = "no tick"
            return

        positions = mt5c.our_positions(symbol)
        pnl = mt5c.basket_profit(positions)
        basket_dir = self._basket_direction(positions) if positions else None

        # Track when a basket first opens, so we can record its duration.
        if positions and self._round_start is None:
            self._round_start = datetime.datetime.now()
        elif not positions:
            self._round_start = None

        # Build the context and ask the strategy what to do.
        ctx = Context(symbol, tick, positions, pnl, basket_dir, mt5c, config)
        signal = self.strategy.signal(ctx)          # for the UI's trend display

        # refresh live account + market snapshot for the UI
        acc = mt5.account_info()
        self.status.update({
            "bid": tick.bid, "ask": tick.ask,
            "spread": round(tick.ask - tick.bid, 5),
            "basket_count": len(positions), "basket_pnl": round(pnl, 2),
            "basket_direction": basket_dir,
            "trend": signal if signal else "FLAT",
        })
        if acc is not None:
            self.status.update({"balance": acc.balance, "equity": acc.equity})

        # Execute the strategy's decision.
        decision = self.strategy.evaluate(ctx)
        if decision.kind == Decision.CLOSE:
            self._record_and_close(positions, pnl, decision.reason)
        elif decision.kind == Decision.OPEN:
            self._open(symbol, decision.direction, "open first trade", decision.lot)
        elif decision.kind == Decision.ADD:
            self._open(symbol, decision.direction,
                       f"add grid trade #{len(positions)+1}", decision.lot)
        else:  # HOLD
            self.status["last_action"] = decision.note or "holding"

    # -- actions ------------------------------------------------------------
    def _open(self, symbol, direction, why, lot=None):
        vol = config.LOT if lot is None else lot
        if config.DRY_RUN:
            self.log(f"DRY-RUN: would {why} ({direction} {vol}).")
            self.status["last_action"] = f"DRY-RUN {why}"
            return
        r = mt5c.open_trade(symbol, direction, vol)
        rc = getattr(r, "retcode", "n/a")
        self.log(f"{why}: {direction} {vol} -> retcode={rc}")
        self.status["last_action"] = f"{why} (rc={rc})"

    def _close_all(self, positions, why):
        self.log(f"{why}. Closing {len(positions)} trades.")
        if config.DRY_RUN:
            self.log("DRY-RUN: would close all here.")
            self.status["last_action"] = f"DRY-RUN {why}"
            return
        n = mt5c.close_all(positions)
        self.log(f"Closed {n}/{len(positions)} trades.")
        self.status["last_action"] = f"{why} - closed {n}"

    def _record_and_close(self, positions, pnl, reason):
        """Close the basket AND save it as one trade round for the stats/table.

        NOTE: pnl here is the combined floating P&L read just before closing.
        Real fills at close can differ by a few cents (spread/slippage); good
        enough for stats. reason is 'target' | 'stop' | 'manual-stop'.
        """
        side = self._basket_direction(positions)
        orders = len(positions)
        opened = self._round_start or datetime.datetime.now()
        closed = datetime.datetime.now()

        label = {"target": "TARGET HIT", "stop": "BASKET STOP",
                 "manual-stop": "MANUAL STOP"}.get(reason, reason)
        self._close_all(positions, f"{label} (${pnl:+.2f})")

        record = {
            "symbol": self.status.get("symbol"),
            "strategy": self.strategy.key,
            "side": side,
            "orders": orders,
            "opened": opened.strftime("%Y-%m-%d %H:%M:%S"),
            "closed": closed.strftime("%Y-%m-%d %H:%M:%S"),
            "duration_sec": int((closed - opened).total_seconds()),
            "pnl": round(pnl, 2),
            "outcome": "win" if pnl >= 0 else "loss",
            "reason": reason,
        }
        self._round_start = None
        # Persist + refresh stats. Wrapped so a storage hiccup can never stop
        # trading (the basket is already closed by this point).
        try:
            store.append_trade(record)
            self.status["stats"] = store.compute_stats(store.load_trades())
            self.log(f"Recorded round #{record.get('id','?')}: {side} x{orders} "
                     f"= ${pnl:+.2f} ({record['outcome']}).")
        except Exception as e:
            self.log(f"Could not persist round (trade still closed fine): {e!r}")

    def _sleep(self):
        # Sleep in small slices so the kill switch feels responsive.
        end = time.time() + config.LOOP_SECONDS
        while time.time() < end and not self.stop_event.is_set():
            time.sleep(0.1)
