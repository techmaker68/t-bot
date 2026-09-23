"""Demo-only single-position pullback strategy."""

import math
import time
from datetime import datetime, timezone

import MetaTrader5 as mt5

from .base import Strategy, Decision


class PullbackScalp(Strategy):
    key = "pullback_scalp"
    name = "Pullback Scalp"
    description = (
        "One position; M5 trend, M1 pullback; "
        "broker SL/TP. Demo candidate."
    )

    lot = 0.01

    # USD account, gross planned amounts before execution changes.
    max_risk = 2.00
    min_risk = 0.40
    minimum_target = 1.00
    reward_risk = 1.5

    # Max price drift (as a fraction of M1 ATR) between signal confirmation
    # and order placement before the entry is abandoned. These are momentum
    # breakout entries, so a too-tight value rejects almost everything; the
    # structural stop + risk band still bound the actual risk of the fill.
    entry_slippage_atr = 0.40
    entry_max_age = 5.0  # seconds since the confirming tick

    cooldown = 120       # seconds after a closed trade
    max_hold = 600       # seconds in a position
    daily_loss = 5.00    # pause new entries after this realized loss
    max_losses = 3       # consecutive losses before daily pause

    def __init__(self, config):
        super().__init__(config)
        self._bar = None
        self._trend = None
        self._plan = None
        self._entry_blocked = False
        self._account = None

    def params(self):
        # Dashboard shows the minimum target and maximum planned risk.
        # Actual broker TP varies with the structural stop distance.
        return dict(
            LOT=self.lot,
            MAX_TRADES=1,
            GRID_STEP=0,
            PROFIT_TARGET=self.minimum_target,
            BASKET_STOP=-self.max_risk,
            TREND_MA_PERIOD=20,
        )

    def signal(self, ctx):
        # Display only. evaluate() updates the cached trend.
        return self._trend

    @staticmethod
    def _ema(values, period):
        value = float(values[0])
        result = []

        for x in values:
            value += 2 / (period + 1) * (float(x) - value)
            result.append(value)

        return result

    @staticmethod
    def _bars(symbol, timeframe, count):
        # Index 1 excludes the currently forming candle.
        rows = mt5.copy_rates_from_pos(
            symbol, timeframe, 1, count
        )

        if rows is None or len(rows) < count:
            return []

        return [
            dict(
                time=int(r["time"]),
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
            )
            for r in rows
        ]

    def _daily_limits(self, symbol, now):
        start = now.replace(
            hour=0, minute=0, second=0, microsecond=0
        )

        deals = mt5.history_deals_get(start, now)

        if deals is None:
            return None

        own = [
            d for d in deals
            if d.magic == self.config.MAGIC
            and d.symbol == symbol
        ]

        cash = sum(
            d.profit + d.swap + d.commission + d.fee
            for d in own
        )

        groups = {}
        last_exit = 0

        for d in own:
            groups.setdefault(d.position_id, []).append(d)

            if d.entry in (
                mt5.DEAL_ENTRY_OUT,
                mt5.DEAL_ENTRY_OUT_BY,
            ):
                last_exit = max(last_exit, d.time)

        outcomes = []

        for ds in groups.values():
            exits = [
                d for d in ds
                if d.entry in (
                    mt5.DEAL_ENTRY_OUT,
                    mt5.DEAL_ENTRY_OUT_BY,
                )
            ]

            if exits:
                outcomes.append((
                    max(d.time_msc for d in exits),
                    sum(
                        d.profit + d.swap + d.commission + d.fee
                        for d in ds
                    ),
                ))

        streak = 0

        for _, pnl in sorted(outcomes, reverse=True):
            if pnl >= 0:
                break
            streak += 1

        return cash, streak, last_exit

    def evaluate(self, ctx):
        now = time.time()

        # Manage existing positions before requesting indicators/history.
        if ctx.count:
            if ctx.count != 1:
                return Decision.close(
                    "pullback_unexpected_positions"
                )

            p = ctx.positions[0]

            if p.sl <= 0 or p.tp <= 0:
                return Decision.close(
                    "pullback_missing_protection"
                )

            buy = p.type == mt5.POSITION_TYPE_BUY
            mark = ctx.bid if buy else ctx.ask

            if (
                (buy and mark <= p.sl)
                or (not buy and mark >= p.sl)
            ):
                return Decision.close("pullback_stop")

            if (
                (buy and mark >= p.tp)
                or (not buy and mark <= p.tp)
            ):
                return Decision.close("pullback_target")

            if now - p.time >= self.max_hold:
                return Decision.close("pullback_time_exit")

            return Decision.hold(
                "one protected position; no additions"
            )

        if self._entry_blocked:
            return Decision.hold(
                "unconfirmed order outcome: "
                "inspect MT5 before restarting"
            )

        if not ctx.symbol.upper().startswith("XAUUSD"):
            return Decision.hold("pullback requires XAUUSD")

        acc = mt5.account_info()

        if (
            acc is None
            or acc.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO
            or acc.currency != "USD"
            or acc.margin_mode
            != mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING
        ):
            return Decision.hold(
                "requires USD hedging DEMO account"
            )

        identity = (acc.login, acc.server)

        if (
            self._account is not None
            and self._account != identity
        ):
            return Decision.hold(
                "account changed; restart flat"
            )

        self._account = identity

        if abs(now - ctx.tick.time) > 5:
            return Decision.hold("stale quote")

        # Do not open alongside manual trades or another bot.
        positions = mt5.positions_get(symbol=ctx.symbol)

        if positions is None or positions:
            return Decision.hold(
                "symbol occupied or position query unavailable"
            )

        minute = int(ctx.tick.time) // 60

        if self._bar == minute:
            return Decision.hold("waiting for next M1 close")

        self._bar = minute
        self._plan = None
        self._trend = None

        limits = self._daily_limits(
            ctx.symbol, datetime.now(timezone.utc)
        )

        if limits is None:
            return Decision.hold("daily history unavailable")

        cash, streak, last_exit = limits

        if (
            cash <= -self.daily_loss
            or streak >= self.max_losses
        ):
            return Decision.hold(
                "daily loss pause until next UTC day"
            )

        if now - last_exit < self.cooldown:
            return Decision.hold("post-trade cooldown")

        m1 = self._bars(ctx.symbol, mt5.TIMEFRAME_M1, 30)
        m5 = self._bars(ctx.symbol, mt5.TIMEFRAME_M5, 100)

        if not m1 or not m5:
            return Decision.hold("warming up closed candles")

        if not 0 <= ctx.tick.time - (m1[-1]["time"] + 60) <= 5:
            return Decision.hold("M1 signal is stale")

        if not 0 <= ctx.tick.time - (m5[-1]["time"] + 300) < 300:
            return Decision.hold("M5 trend is stale")

        if any(
            m1[i]["time"] - m1[i - 1]["time"] != 60
            for i in range(len(m1) - 15, len(m1))
        ):
            return Decision.hold("M1 history gap")

        if any(
            m5[i]["time"] - m5[i - 1]["time"] != 300
            for i in range(len(m5) - 5, len(m5))
        ):
            return Decision.hold("M5 history gap")

        closes = [b["close"] for b in m5]
        fast = self._ema(closes, 20)
        slow = self._ema(closes, 50)

        up = (
            closes[-1] > fast[-1] > slow[-1]
            and fast[-1] > fast[-4]
        )

        down = (
            closes[-1] < fast[-1] < slow[-1]
            and fast[-1] < fast[-4]
        )

        self._trend = (
            "BUY" if up else "SELL" if down else None
        )

        if not self._trend:
            return Decision.hold("no M5 trend")

        atr = sum(
            max(
                m1[i]["high"] - m1[i]["low"],
                abs(m1[i]["high"] - m1[i - 1]["close"]),
                abs(m1[i]["low"] - m1[i - 1]["close"]),
            )
            for i in range(len(m1) - 14, len(m1))
        ) / 14

        previous, current = m1[-2:]
        average = sum(b["close"] for b in m1[-6:-1]) / 5
        span = current["high"] - current["low"]

        if atr <= 0 or not 0 < span <= 1.5 * atr:
            return Decision.hold("unsuitable candle range")

        buy = (
            up
            and previous["low"] <= average
            and previous["close"] < previous["open"]
            and current["close"] > previous["high"]
            and current["close"] > current["open"]
            and current["close"] >= current["low"] + .7 * span
        )

        sell = (
            down
            and previous["high"] >= average
            and previous["close"] > previous["open"]
            and current["close"] < previous["low"]
            and current["close"] < current["open"]
            and current["close"] <= current["low"] + .3 * span
        )

        if not (buy or sell):
            return Decision.hold("no confirmed pullback")

        self._plan = dict(
            direction="BUY" if buy else "SELL",
            close=current["close"],
            atr=atr,
            timestamp=ctx.tick.time,
            low=min(previous["low"], current["low"]),
            high=max(previous["high"], current["high"]),
        )

        return Decision.open(
            self._plan["direction"], self.lot
        )

    def prepare_order(self, symbol, direction, volume):
        """Build request; the engine validates and submits it."""

        p = self._plan

        if (
            p is None
            or direction != p["direction"]
            or volume != self.lot
        ):
            raise ValueError("missing or mismatched pullback plan")

        acc = mt5.account_info()

        if (
            acc is None
            or (acc.login, acc.server) != self._account
            or acc.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO
        ):
            raise ValueError("account changed")

        positions = mt5.positions_get(symbol=symbol)

        if positions is None or positions:
            raise ValueError(
                "symbol occupied or positions unavailable"
            )

        tick = mt5.symbol_info_tick(symbol)
        info = mt5.symbol_info(symbol)

        if (
            tick is None
            or info is None
            or abs(time.time() - tick.time) > 5
        ):
            raise ValueError("missing/stale market data")

        if time.time() - p["timestamp"] > self.entry_max_age:
            raise ValueError(
                "entry aged out: signal older than "
                f"{self.entry_max_age:.0f}s"
            )

        drift = abs(tick.bid - p["close"])
        if drift > self.entry_slippage_atr * p["atr"]:
            raise ValueError(
                f"entry drifted {drift:.2f} past "
                f"{self.entry_slippage_atr:.2f} x ATR tolerance"
            )

        if (
            not info.volume_min <= volume <= info.volume_max
            or abs(
                volume / info.volume_step
                - round(volume / info.volume_step)
            ) > 1e-7
        ):
            raise ValueError("unsupported lot size")

        buy = direction == "BUY"
        kind = (
            mt5.ORDER_TYPE_BUY if buy
            else mt5.ORDER_TYPE_SELL
        )

        entry = tick.ask if buy else tick.bid
        spread = tick.ask - tick.bid

        if spread < 0:
            raise ValueError("invalid quote")

        sl = (
            p["low"] - .1 * p["atr"]
            if buy
            else p["high"] + .1 * p["atr"] + spread
        )

        step = info.trade_tick_size or info.point

        # Round toward entry rather than enlarging planned stop risk.
        sl = (
            math.ceil(sl / step) if buy
            else math.floor(sl / step)
        ) * step
        sl = round(sl, info.digits)

        loss = mt5.order_calc_profit(
            kind, symbol, volume, entry, sl
        )

        unit = mt5.order_calc_profit(
            mt5.ORDER_TYPE_BUY,
            symbol,
            volume,
            tick.ask,
            tick.ask + 1,
        )

        if (
            loss is None
            or unit is None
            or not math.isfinite(loss)
            or not math.isfinite(unit)
            or unit <= 0
            or not self.min_risk <= -loss <= self.max_risk
        ):
            raise ValueError(
                "structural stop outside risk budget"
            )

        target = max(
            self.minimum_target,
            self.reward_risk * -loss,
        )

        if spread * unit > min(.20 * target, .25 * -loss):
            raise ValueError("spread too expensive")

        tp = entry + (1 if buy else -1) * target / unit

        tp = (
            math.floor(tp / step) if buy
            else math.ceil(tp / step)
        ) * step
        tp = round(tp, info.digits)

        minimum = info.trade_stops_level * info.point

        if (
            buy
            and (
                not sl < tick.bid < tp
                or min(tick.bid - sl, tp - tick.bid) < minimum
            )
            or not buy
            and (
                not tp < tick.ask < sl
                or min(sl - tick.ask, tick.ask - tp) < minimum
            )
        ):
            raise ValueError(
                "broker stop distance not satisfied"
            )

        filling = (
            mt5.ORDER_FILLING_FOK
            if info.filling_mode & 1
            else mt5.ORDER_FILLING_IOC
            if info.filling_mode & 2
            else mt5.ORDER_FILLING_RETURN
        )

        return dict(
            action=mt5.TRADE_ACTION_DEAL,
            symbol=symbol,
            volume=volume,
            type=kind,
            price=entry,
            sl=sl,
            tp=tp,
            deviation=self.config.DEVIATION,
            magic=self.config.MAGIC,
            comment="pullback-v1",
            type_time=mt5.ORDER_TIME_GTC,
            type_filling=filling,
        )