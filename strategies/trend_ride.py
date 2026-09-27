"""
Strategy 12 — "Trend Ride" (with trailing profit-lock + smart re-entry)

Enter ONE trade in the confirmed trend direction. Two ways out:
  * TREND REVERSAL — the slope-confirmed trend flips to the opposite side.
    The trade closes and the next loop opens the FLIP (opposite direction).
  * TRAILING PROFIT-LOCK — once the trade is far enough in profit it arms a
    trailing stop; if it then gives back too much from its peak it closes,
    banking the winner instead of riding it all the way back down at the turn.

RE-ENTRY (the important part)
  After a trailing-lock (or hard-stop) exit, the trend is usually still valid,
  but we do NOT re-enter immediately — that would just churn spread on a normal
  pullback. Instead we wait for the trend to PROVE it resumed: price must make a
  NEW extreme beyond the closed trade's peak (a new high for BUY, new low for
  SELL). A genuine trend REVERSAL, by contrast, opens the opposite side at once.

HONEST CAVEAT
  No rule perfectly separates a pullback from a reversal. Sometimes the trailing
  lock exits and the trend resumes a hair later without you (a miss); sometimes
  it saves you from giving a winner back. The trail settings are the dial:
  tighter give-back locks more but exits earlier; looser rides longer.

CONFIG USED
  trend_ma_period (own, default 12 = 1h), TREND_SLOPE_LOOKBACK, LOT.
  GRID_STEP / PROFIT_TARGET / BASKET_STOP from config.py are NOT used.
"""

from .base import Decision
from .grid_trend_confirmed import GridTrendConfirmed


class TrendRide(GridTrendConfirmed):
    key = "trend_ride"
    name = "Trend Ride (v12)"
    description = ("One position in the confirmed trend; trailing profit-lock "
                  "on winners, flips on reversal, re-enters on a new extreme.")

    trend_ma_period = 20       # M5 x 20 = ~100-min trend. Backtest-tuned: the
                               # 18-24 band (1.5-2h) is a robust plateau; 28-32
                               # goes negative. 12 (1h) was near break-even.

    # True  = also close when the trend becomes unclear (price/slope disagree).
    # False = hold through neutral; only close on a real flip or the trail lock.
    exit_on_neutral = False

    # Optional hard safety stop on the trade, in account dollars (must be < 0).
    # None = no fixed stop. The trailing lock and reversal are the real exits.
    hard_stop = None

    # Trailing profit-lock (in account dollars, on the single open trade):
    #   arm once floating profit first reaches `trail_start`, then close if it
    #   gives back `trail_giveback` from its highest point. The peak keeps
    #   trailing up while the trend runs, so a strong move is NOT capped.
    #   Set trail_start = None to disable the lock (reversal-only exit).
    trail_start = 3.0          # Backtest-tuned up from 1.5: capping wins at
                               # +$1.5 threw away the fat tail trend-following
                               # lives on. +$3 lets a real move run before locking.
    trail_giveback = 0.5

    # Volatility / spike entry filter: skip opening a new trade when the latest
    # candle's range is more than `max_entry_range_ratio` times the average range
    # of the prior `range_period` candles (a news/spike bar). This avoids entering
    # into violent moves that reverse in one bar. None = filter off.
    range_period = 20
    max_entry_range_ratio = 2.5

    # Efficiency-Ratio trend-quality filter: only OPEN when the market is
    # genuinely directional. ER over `er_period` closes = |net move| / sum of
    # bar-to-bar moves (~1 = clean trend, ~0 = chop). Skip entries when
    # ER < `min_er`. Backtest-tuned: a light gate (ER20 >= 0.20) skips the
    # choppiest ~24% of setups and lifts profit factor 1.19 -> 1.25 with fewer,
    # higher-quality trades, positive in every walk-forward quarter. Set
    # min_er = 0 (or None) to disable.
    er_period = 20
    min_er = 0.20

    def __init__(self, config):
        super().__init__(config)
        if self.hard_stop is not None and self.hard_stop >= 0:
            raise ValueError("hard_stop must be negative (a loss) or None")
        if self.trail_start is not None and (
                self.trail_start <= 0 or self.trail_giveback <= 0):
            raise ValueError("trail_start and trail_giveback must be positive")
        self._reset_trade()
        # {"dir","level"}: after a same-direction lock/stop, hold that direction
        # out until price makes a new extreme beyond `level`. None = no gate.
        self._reenter_gate = None

    def _reset_trade(self):
        self._ticket = None
        self._peak_pnl = None
        self._peak_price = None
        self._armed = False

    def params(self):
        return {
            "PROFIT_TARGET": self.trail_start or 0,   # shown as the trail arm level
            "BASKET_STOP": self.hard_stop or 0,       # 0 = none
            "GRID_STEP": 0,                           # no grid
            "MAX_TRADES": 1,
            "TREND_MA_PERIOD": self._p("trend_ma_period", "TREND_MA_PERIOD"),
            "LOT": self._p("base_lot", "LOT"),
        }

    def _arm_reentry_gate(self, direction):
        # Only re-enter `direction` once price beats this trade's peak (resume).
        if self._peak_price is not None:
            self._reenter_gate = {"dir": direction, "level": self._peak_price}

    def evaluate(self, ctx):
        want = self.signal(ctx)   # BUY / SELL / None (respects manual override)

        # ---- Flat: decide whether to open ----
        if ctx.count == 0:
            self._reset_trade()

            if want not in ("BUY", "SELL"):
                return Decision.hold("no confirmed trend")

            gate = self._reenter_gate
            if gate is not None and gate["dir"] == want:
                # Same trend we locked out of: wait for a fresh push past the peak.
                resumed = ((want == "BUY" and ctx.mid >= gate["level"]) or
                           (want == "SELL" and ctx.mid <= gate["level"]))
                if not resumed:
                    return Decision.hold(
                        f"{want} paused; waiting for a new extreme past "
                        f"{gate['level']:.2f}")

            # Volatility / spike filter: don't enter on an abnormally large candle
            # (news bar) — those are the trades that reverse in one bar. Keep the
            # re-entry gate intact so we can still enter once things settle.
            if self.max_entry_range_ratio is not None:
                rr = ctx.range_ratio(self.range_period)
                if rr is not None and rr > self.max_entry_range_ratio:
                    return Decision.hold(
                        f"spike candle {rr:.1f}x avg range — skip entry")

            # Trend-quality (Efficiency Ratio) filter: only enter when the market
            # is genuinely directional; skip chop. Keep the re-entry gate intact.
            if self.min_er:
                er = ctx.er(self.er_period)
                if er is not None and er < self.min_er:
                    return Decision.hold(
                        f"chop: ER {er:.2f} < {self.min_er:.2f} — skip entry")

            # A flip to the opposite side, or a confirmed resume -> open.
            self._reenter_gate = None
            return Decision.open(want, self._p("base_lot", "LOT"))

        # ---- Holding: manage the single position ----
        held = ctx.direction
        pos = ctx.positions[0]

        if self._ticket != pos.ticket:          # new trade -> start tracking it
            self._ticket = pos.ticket
            self._peak_pnl = ctx.pnl
            self._peak_price = ctx.mid
            self._armed = False

        if ctx.pnl > self._peak_pnl:
            self._peak_pnl = ctx.pnl
        self._peak_price = (max(self._peak_price, ctx.mid) if held == "BUY"
                            else min(self._peak_price, ctx.mid))

        # 1) Hard safety stop (optional). Gate same-direction re-entry.
        if self.hard_stop is not None and ctx.pnl <= self.hard_stop:
            self._arm_reentry_gate(held)
            return Decision.close("hard_stop")

        # 2) Trend reversal -> close and flip (opposite opens next loop, no gate).
        if want is not None and want != held:
            self._reenter_gate = None
            return Decision.close("trend_reversed")

        # 3) Trailing profit-lock: arm at trail_start, exit on giveback from peak.
        if self.trail_start is not None:
            if not self._armed and self._peak_pnl >= self.trail_start:
                self._armed = True
            if self._armed and (self._peak_pnl - ctx.pnl) >= self.trail_giveback:
                self._arm_reentry_gate(held)
                return Decision.close("trail_lock")

        # 4) Optional: close when the trend goes unclear.
        if want is None and self.exit_on_neutral:
            self._reenter_gate = None
            return Decision.close("trend_lost")

        return Decision.hold(
            f"riding {held} / pnl ${ctx.pnl:.2f} / peak ${self._peak_pnl:.2f}"
            + (" [locked]" if self._armed else ""))
