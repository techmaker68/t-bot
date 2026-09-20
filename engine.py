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


class TradingEngine:
    def __init__(self, log_fn=None):
        # Where log lines go. Default: print to console.
        self._log_fn = log_fn or (lambda m: print(m, flush=True))
        self.stop_event = threading.Event()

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
            "config": {
                "LOT": config.LOT,
                "MAX_TRADES": config.MAX_TRADES,
                "GRID_STEP": config.GRID_STEP,
                "PROFIT_TARGET": config.PROFIT_TARGET,
                "BASKET_STOP": config.BASKET_STOP,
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

    # -- strategy helpers ---------------------------------------------------
    def _trend_direction(self, symbol, price):
        ma = mt5c.moving_average(symbol, config.TREND_MA_PERIOD)
        if ma is None:
            return None
        return "BUY" if price > ma else "SELL"

    def _worst_entry_price(self, positions, direction):
        prices = [p.price_open for p in positions]
        return min(prices) if direction == "BUY" else max(prices)

    def _should_add_grid(self, positions, direction, price):
        anchor = self._worst_entry_price(positions, direction)
        if direction == "BUY":
            return price <= anchor - config.GRID_STEP
        return price >= anchor + config.GRID_STEP

    def _basket_direction(self, positions):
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

                tick = mt5c.get_tick(symbol)
                if tick is None:
                    self.log("No tick (market closed?). Waiting...")
                    self.status["last_action"] = "no tick"
                    self._sleep()
                    continue

                mid = (tick.bid + tick.ask) / 2
                positions = mt5c.our_positions(symbol)
                pnl = mt5c.basket_profit(positions)

                # refresh live account + market snapshot for the UI
                acc = mt5.account_info() or acc
                self.status.update({
                    "bid": tick.bid, "ask": tick.ask,
                    "spread": round(tick.ask - tick.bid, 5),
                    "basket_count": len(positions), "basket_pnl": round(pnl, 2),
                    "basket_direction": self._basket_direction(positions) if positions else None,
                    "balance": acc.balance, "equity": acc.equity,
                    "trend": self._trend_direction(symbol, mid),
                })

                # WIN / STOP exits
                if positions and pnl >= config.PROFIT_TARGET:
                    self._close_all(positions, f"TARGET HIT (+${pnl:.2f})")
                    self._sleep(); continue
                if positions and pnl <= config.BASKET_STOP:
                    self._close_all(positions, f"BASKET STOP (${pnl:.2f})")
                    self._sleep(); continue

                # open first trade
                if not positions:
                    direction = self.status["trend"]
                    if direction is None:
                        self.log("Trend filter not ready (need candles). Waiting...")
                        self.status["last_action"] = "waiting for trend"
                    else:
                        self._open(symbol, direction, "open first trade")
                    self._sleep(); continue

                # add a grid level
                direction = self._basket_direction(positions)
                if len(positions) < config.MAX_TRADES and \
                        self._should_add_grid(positions, direction, mid):
                    self._open(symbol, direction,
                               f"add grid trade #{len(positions)+1}")
                else:
                    self.status["last_action"] = f"holding {len(positions)} trades"

                self._sleep()

        finally:
            self.status["running"] = False
            mt5c.shutdown()
            self.log("Disconnected from MT5. Engine stopped.")

    # -- actions ------------------------------------------------------------
    def _open(self, symbol, direction, why):
        if config.DRY_RUN:
            self.log(f"DRY-RUN: would {why} ({direction} {config.LOT}).")
            self.status["last_action"] = f"DRY-RUN {why}"
            return
        r = mt5c.open_trade(symbol, direction)
        rc = getattr(r, "retcode", "n/a")
        self.log(f"{why}: {direction} {config.LOT} -> retcode={rc}")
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

    def _sleep(self):
        # Sleep in small slices so the kill switch feels responsive.
        end = time.time() + config.LOOP_SECONDS
        while time.time() < end and not self.stop_event.is_set():
            time.sleep(0.1)
