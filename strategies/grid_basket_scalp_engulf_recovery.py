"""
Strategy — "Grid Basket Scalp — Engulf Recovery"

A SEPARATE, self-contained variant of the Layered Recovery strategy. It changes
ONLY *when* recovery legs are added, and nothing else:

  LAYERED (parent)  : park the stuck basket at a fixed floating loss
                      (recovery_trigger, e.g. -$50) and then add recovery bursts
                      blindly / on a click.
  ENGULF RECOVERY   : once the basket is underwater past a small MIN-DRAWDOWN
                      gate (recovery_trigger, default -$10), a recovery BURST is
                      added ONLY when a CONFIRMING ENGULFING candle prints in the
                      basket's direction — a bullish engulf for a stuck long, a
                      bearish engulf for a stuck short (reversal confirmation).
                      No engulf -> no add; it just waits.

So the "fixed dollar check" that fires the adds is replaced by a price-action
reversal signal: we only throw good money after the stuck basket when the market
actually confirms a bounce, not at an arbitrary loss level.

Everything else is INHERITED unchanged from GridBasketScalpLayered and is fully
isolated to this strategy (its own `key`): the parked/recovery ticket grouping,
restart-safe persistence (layered_state.json), per-basket ARM/FLOOR/GIVEBACK
trailing, the hard total-leg cap, the whole-episode green exit (close everything
once parked + banked scalps net >= target), and the wide catastrophe basket_stop
last line. Selecting another strategy is completely unaffected by this file.

CONFIG (class attrs; tune per instance from the dashboard where exposed)
  recovery_trigger  -> MIN DRAWDOWN ($) that arms engulf-recovery (parks basket)
  recovery_legs     -> legs per engulf-confirmed burst
  engulf_tf         -> timeframe for the engulf candle (None = config.TIMEFRAME)
  basket_stop       -> wide catastrophe stop; MUST be looser than recovery_trigger

Demo only, fixed 0.01 lot — same honesty caveats as the parent.
"""

from .grid_basket_scalp_layered import GridBasketScalpLayered


class GridBasketScalpEngulfRecovery(GridBasketScalpLayered):
    key = "grid_basket_scalp_engulf_recovery"
    name = "Grid Basket Scalp — Engulf Recovery"
    adx_min = 0   # ADX entry filter OFF (backtest: ADX HURT it, 0.91->0.84)
    description = ("Like Layered Recovery, but recovery legs are added only when a "
                   "confirming ENGULFING candle prints (bullish for a stuck long / "
                   "bearish for a stuck short) after the basket is underwater past a "
                   "small min-drawdown gate — instead of a fixed dollar trigger. "
                   "Bursts per engulf; bounded legs + wide catastrophe stop. Demo only.")

    # MIN-DRAWDOWN gate: once combined floating sinks to this, the basket PARKS and
    # engulf-recovery arms. (This reuses the parent's `recovery_trigger` as the park
    # level, but here it means "how far underwater before we start watching for an
    # engulf" — much shallower than the parent's -$50.)
    recovery_trigger = -20.0

    # Never blind-scalp: the engulf is the ONLY thing that opens a recovery burst.
    recovery_auto_open = False

    # Legs per engulf-confirmed burst (bounded by the parent's hard total-leg cap
    # = max_trades + recovery_legs).
    recovery_legs = 6

    # Timeframe for the engulf candle. None -> config.TIMEFRAME (the strategy TF).
    engulf_tf = None

    # Wide catastrophe stop on the COMBINED floating — MUST be looser (more negative)
    # than recovery_trigger. Last line of defence if the bounce never comes.
    basket_stop = -100.0

    # ------------------------------------------------------------------ engulf
    def _engulf_confirms(self, ctx, direction):
        """True if the last CLOSED candle is a confirming engulf for `direction`:
        bullish engulf (reversal up) for a stuck LONG, bearish engulf (reversal
        down) for a stuck SHORT. Uses completed candles only (no repaint). Missing
        data -> False (no signal, so we simply don't add)."""
        tf = getattr(self, "engulf_tf", None) or self.config.TIMEFRAME
        cur = ctx.bar_at(tf, 0)      # last completed candle
        prev = ctx.bar_at(tf, 1)     # the one before it
        if not cur or not prev:
            return False
        if direction == "BUY":                       # bullish engulf
            return (cur["close"] > cur["open"] and prev["close"] < prev["open"]
                    and cur["close"] >= prev["open"] and cur["open"] <= prev["close"])
        return (cur["close"] < cur["open"] and prev["close"] > prev["open"]   # bearish
                and cur["close"] <= prev["open"] and cur["open"] >= prev["close"])

    # ------------------------------------------------------------------ guards
    def _guard_block(self, ctx, direction):
        """First-basket opens keep the inherited support/room + RSI guards. Recovery
        bursts are gated by the ENGULF (armed in evaluate), NOT by support/RSI — so
        once parked, a confirmed engulf is enough to add."""
        if self._in_recovery:
            return False, ""
        return super()._guard_block(ctx, direction)

    # ------------------------------------------------------------------ evaluate
    def evaluate(self, ctx):
        """Arm a recovery burst for THIS tick when, while parked (past the min-
        drawdown gate) and with no recovery legs currently in flight, a confirming
        engulf prints. The parent then opens the burst via its _pending_recovery
        path; all other handling is the parent's, unchanged."""
        if self._in_recovery and ctx.count:
            recov = [p for p in ctx.positions if p.ticket not in self._parked]
            if not recov and self._engulf_confirms(ctx, ctx.direction):
                self._pending_recovery = True
        return super().evaluate(ctx)
