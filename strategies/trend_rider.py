"""
Strategy — "Trend Rider — positive-skew trend follower (+ news filter)"

The OPPOSITE structure to the basket scalpers. Every basket strategy caps its win
at a small +$ target and lets the loss run (negative skew) -> PF < 1 by design on
gold. This one flips the skew: ONE position, a SMALL stoppable loss, and a winner
that is LET RUN (no profit cap) via a trailing lock. That positive-skew shape is
the only thing in this project that has ever backtested PF > 1 (the old Trend Ride,
PF ~1.19). It trades far less and wins less often, but wins BIG when a trend runs.

SIGNAL (reused brain): Supertrend + EMA stack agree on direction (the Supertrend
strategy's entry, inherited). RSI-exhaustion is OFF by default here — in a trend we
WANT to ride momentum, not fade an overbought reading.

HOW IT TRADES
  - Flat: open ONE 0.01 lot in the signal direction (after a short confirm), UNLESS
    a news blackout is active.
  - In a position, exit on the FIRST of:
      * hard_stop  : small bounded loss (the stoppable loss),
      * trend flip : the signal turns opposite (cap the loss / lock a win early),
      * trail      : once profit arms (>= trail_arm), ride it and close only when it
                     gives back trail_giveback from its PEAK. There is NO fixed
                     profit target -> a strong trend is allowed to pay $20-50.
  So loss is capped small; the winner is uncapped. Positive skew.

NEWS FILTER
  High-impact news is the one thing that beats a trend-follower (a spike against the
  position before the trail arms). `use_news_filter` blocks NEW entries within
  +/- news_blackout_min of any listed event. Event times load from
  data/news_events.txt (one UTC 'YYYY-MM-DD HH:MM:SS' per line, '#' comments) and/or
  config.NEWS_EVENTS (a list of the same strings). With no events the filter is inert
  (so a backtest without an events file just runs the core strategy).

HONEST NOTE
  Even done right this is a THIN edge on an efficient market — expect PF ~1.1-1.25
  at best, not a money printer. The trailing winner is the edge, so DON'T winner-cap
  it when scoring. Demo only, fixed 0.01 lot.

CONFIG: hard_stop (a live property reading config.TREND_RIDER_STOP, dashboard-
  editable; falls back to _default_stop, and a setattr pins a fixed value for
  backtests), plus class attrs trail_arm, trail_giveback, close_on_flip,
  entry_confirm, use_news_filter, news_blackout_min and the inherited signal knobs
  (st_period, st_mult, ema_fast, ema_slow, use_rsi).
"""

import os
import datetime

from .grid_basket_scalp_supertrend import GridBasketScalpSupertrend
from .base import Decision


class TrendRider(GridBasketScalpSupertrend):
    key = "trend_rider"
    name = "Trend Rider — positive-skew trend follower"
    adx_min = 0   # ADX entry filter OFF (has its own positive-skew edge; not in the ADX sweep)
    description = ("Single-entry trend follower (Supertrend + EMA): SMALL stoppable "
                  "loss, winner LET RUN via a trailing lock (no profit cap) — the "
                  "positive-skew shape that can reach PF > 1. News-blackout filter on "
                  "entries. The opposite of the basket scalpers. Demo only.")

    # --- single entry, no grid ---
    max_trades = 1
    burst_open = 0
    base_lot = None        # None -> config.LOT (0.01)
    use_rsi = False        # ride momentum; don't fade overbought in a trend
    st_mult = 5.0          # wider Supertrend band than the basket default (3.0): fewer,
                           # cleaner trend rides. Tuned best (PF 1.27, 4/4 quarters); the
                           # stop is insensitive but this +2 is the signal lever.

    # --- positive-skew exits: small loss, big trailed (uncapped) win ---
    _default_stop  = -5.0  # fallback when config.TREND_RIDER_STOP is unset/invalid
    trail_arm      = 3.0   # arm the trail once profit reaches this
    trail_giveback = 1.0   # armed: close when profit gives back this from its PEAK
    close_on_flip  = True  # also exit if the trend signal flips opposite
    entry_confirm  = 2     # consecutive signal checks before opening (anti-whipsaw)

    # --- news filter (blocks NEW entries near listed events) ---
    use_news_filter   = True
    news_blackout_min = 30     # minutes each side of an event

    def __init__(self, config):
        self._hard_stop_override = None   # set this (e.g. backtest) to pin a value
        super().__init__(config)
        self._peak = 0.0
        self._armed = False
        self._sig_dir = None
        self._sig_n = 0
        self._events = self._load_events()

    # -- stop: dashboard-editable via config.TREND_RIDER_STOP (live), with a
    #    setter so backtest overrides (setattr) still pin a fixed value ----------
    @property
    def hard_stop(self):
        if self._hard_stop_override is not None:
            return self._hard_stop_override
        v = getattr(self.config, "TREND_RIDER_STOP", None)
        try:
            fv = float(v)
            if fv < 0:
                return fv
        except (TypeError, ValueError):
            pass
        return self._default_stop

    @hard_stop.setter
    def hard_stop(self, value):
        self._hard_stop_override = value

    # -- news events -------------------------------------------------------
    def _load_events(self):
        raw = list(getattr(self.config, "NEWS_EVENTS", []) or [])
        ddir = getattr(self.config, "DATA_DIR", None) or "data"
        try:
            with open(os.path.join(ddir, "news_events.txt"), encoding="utf-8") as f:
                raw += [ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
        except OSError:
            pass
        out = []
        for s in raw:
            try:
                dt = datetime.datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=datetime.timezone.utc)
                out.append(dt.timestamp())
            except (ValueError, TypeError):
                pass
        return sorted(out)

    def _in_news_blackout(self, ctx):
        if not self.use_news_filter or not self._events:
            return False
        t = getattr(ctx.tick, "time", None)
        if t is None:
            return False
        w = float(self.news_blackout_min) * 60.0
        for e in self._events:
            if abs(t - e) <= w:
                return True
            if e - t > w:
                break                    # events sorted; no later one can match
        return False

    def _reset_trail(self):
        self._peak = 0.0
        self._armed = False

    # -- main loop ---------------------------------------------------------
    def evaluate(self, ctx):
        # manage an open position (positive-skew exits)
        if ctx.count:
            direction = ctx.direction
            pnl = ctx.pnl
            if pnl <= self.hard_stop:                       # small bounded loss
                self._reset_trail()
                return Decision.close("stop")
            if self.close_on_flip:                          # trend turned against us
                trend = self.signal(ctx)
                opp = {"BUY": "SELL", "SELL": "BUY"}.get(direction)
                if trend is not None and trend == opp:
                    self._reset_trail()
                    return Decision.close("trend flip")
            if pnl > self._peak:
                self._peak = pnl
            if not self._armed and self._peak >= self.trail_arm:
                self._armed = True
            if self._armed and (self._peak - pnl) >= self.trail_giveback:
                self._reset_trail()                         # ride done -> lock the win
                return Decision.close("trail")
            return Decision.hold(f"riding {direction} {pnl:+.1f} (peak {self._peak:.1f})")

        # flat -> consider a new entry
        self._reset_trail()
        direction = self.signal(ctx)
        if direction is None:
            self._sig_dir = None
            self._sig_n = 0
            return Decision.hold("no trend")
        if self._sig_dir == direction:
            self._sig_n += 1
        else:
            self._sig_dir = direction
            self._sig_n = 1
        if self._sig_n < max(1, int(self.entry_confirm)):
            return Decision.hold(f"confirming {direction} {self._sig_n}/{self.entry_confirm}")
        if self._in_news_blackout(ctx):
            return Decision.hold("news blackout")
        return Decision.open(direction, self.lot_for(1))
