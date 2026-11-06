"""
Strategy — "Grid Basket Scalp — Layered Recovery (park + scalp)"

The TRUE version of "keep scalping while a basket is stuck": when the open basket
sinks to a big floating loss it gets PARKED (frozen, held, no stop of its own),
and a SEPARATE recovery sub-basket starts scalping in the SAME direction — opening
a few legs, closing them the moment that sub-basket alone is +`profit_target`, then
reopening — banking small wins while the parked basket waits for price to come back.

This differs from `grid_basket_scalp_recovery` (which just averages more legs into
ONE basket). Here the two groups are tracked separately by ticket:
  - PARKED group  : the stuck legs. Held until THEY recover to +`profit_target`
                    (price returns), then the whole episode closes green.
  - RECOVERY group: fresh scalps, same direction, closed independently at
                    +`profit_target` and reopened — harvesting the oscillation
                    (great in the kind of range where a basket gets stuck).

WHY IT CAN HELP (and the honest danger)
  In a RANGE (exactly when a basket gets stuck), the recovery scalps harvest the
  up-and-down while the parked basket waits for the mean to return — you earn
  instead of sitting dead underwater. The DANGER is a real TREND: the recovery
  scalps (same direction as the loser) then ALSO get caught, so parked + recovery
  both sink together. That is bounded two ways, unlike a martingale:
    - concurrent legs are capped (`max_trades` parked + `recovery_legs` recovery),
    - a WIDE combined catastrophe `basket_stop` closes EVERYTHING as the last line.
  It does not beat a trend; it just converts dead waiting-time into scalps and caps
  the damage. Demo only, fixed 0.01 lot.

The recovery grouping is PERSISTED (data/<instance>/layered_state.json) so a
restart mid-episode re-adopts the parked/recovery split instead of orphaning it.
Recovery legs burst OPEN and burst CLOSE (all at once), capped at a hard total.

CONFIG (strategy defaults; sweepable from the Backtest tab)
  recovery_trigger, recovery_legs, recovery_target / parked_target
  (None -> profit_target), max_trades, basket_stop (wide catastrophe, MUST be
  looser than recovery_trigger).
"""

import os
import json

from .grid_basket_scalp import GridBasketScalp
from .entry_guards import EntryGuards
from .base import Decision


class GridBasketScalpLayered(EntryGuards, GridBasketScalp):
    key = "grid_basket_scalp_layered"
    name = "Grid Basket Scalp — Layered Recovery"
    adx_min = 30   # ADX(14)>=30 entry filter (backtest 0.90->0.92, less bleed)
    description = ("When a basket gets stuck at a big loss it is PARKED and a "
                  "separate same-direction recovery basket scalps small wins "
                  "(+$ target, reopen) while the parked one waits for price to "
                  "return. Range-harvesting; bounded leg count + wide catastrophe "
                  "stop. Demo only.")

    # ENTRY GUARDS (support/room + RSI) — see strategies/entry_guards.py. Don't open
    # a NEW basket into support / at a new low / when oversold (mirror for longs);
    # inherited by GridBasketScalpMA200. Thresholds default from the mixin; override
    # here (support_buffer, rsi_*) to tune. Set either flag False to turn it off.
    require_room = True
    use_rsi = True

    recovery_trigger = -50.0   # combined floating $ that PARKS the basket + starts recovery
    recovery_legs = 6          # legs in each recovery sub-basket
    recovery_target = None     # +$ to close the recovery group (None -> profit_target)
    parked_target = None       # +$ the PARKED group must recover to (None -> profit_target)

    # TRAILING PROFIT (per basket) — applies to BOTH the normal basket and each
    # recovery scalp. Same ARM / FLOOR / GIVEBACK model as basket_scalp_ema_pullback:
    #   * ARM when profit reaches trail_arm ($3). Once armed, RIDE and close when
    #     profit gives back trail_giveback from its peak — so a basket that keeps
    #     running banks more (peak $5, giveback $0.6 -> close $4.4).
    #   * FLOOR (pre-arm lock): if profit climbs to trail_floor ($2.4) but NOT all
    #     the way to the arm ($3), then fades back to the floor -> close at the floor.
    #     i.e. "didn't reach $3, came back to $2.4 -> take $2.4".
    #   * Below the floor there is NO lock yet (it keeps riding up, no premature take).
    # INVARIANT: trail_arm - trail_giveback >= trail_floor (3.4 - 1.0 = 2.4), so an
    # armed basket can never close BELOW the floor — minimum take is ~$2.4 whether a
    # basket arms (reaches $3.4) or just floors (peaks >= $2.4 but < $3.4, then fades).
    # trail_giveback = 0 -> trailing OFF (fall back to the flat +profit_target take).
    trail_arm      = 3.4     # arm the trail once profit reaches this
    trail_giveback = 1.0     # armed: close when profit gives back this from its peak
    trail_floor    = 2.4     # pre-arm floor: lock & close here if it fades back to it

    # WIDE catastrophe stop on the COMBINED floating — MUST be looser (more negative)
    # than recovery_trigger, or the basket would close before parking. Last line.
    basket_stop = -15.0

    # RECOVERY OPENING — auto vs manual. When False (default), reaching
    # recovery_trigger only PARKS the stuck basket; it does NOT auto-open recovery
    # scalps. A recovery burst then opens ONLY when you click "Add recovery burst"
    # (engine -> request_recovery_burst() sets _pending_recovery), and each burst is
    # gated by the SAME entry guards (support/room + RSI) as a fresh basket. Set True
    # to restore the old behavior (auto-scalp continuously while parked).
    recovery_auto_open = False

    def __init__(self, config):
        super().__init__(config)
        self._in_recovery = False      # True once a basket has been parked
        self._parked = set()           # tickets of the parked (stuck) group
        self._closing_recovery = False # latch: finish closing the recovery group
        self._pending_recovery = False # a manual "Add recovery burst" is requested
        # Trailing-profit peak/arm state, tracked separately for the normal basket
        # and the current recovery scalp group.
        self._norm_peak = 0.0
        self._norm_armed = False
        self._recov_peak = 0.0
        self._recov_armed = False
        # Recovery state is persisted so a RESTART mid-episode resumes correctly
        # (otherwise the parked/recovery grouping is lost and the recovery profit
        # is never harvested). Loaded now; reconciled against live positions on the
        # first evaluate().
        self._pending_state = self._load_state()
        self._restored = False

    # -- restart-safe state persistence -------------------------------------
    def _state_path(self):
        ddir = getattr(self.config, "DATA_DIR", None) or "data"
        return os.path.join(ddir, "layered_state.json")

    def _load_state(self):
        try:
            with open(self._state_path(), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _save_state(self):
        try:
            os.makedirs(os.path.dirname(self._state_path()), exist_ok=True)
            with open(self._state_path(), "w", encoding="utf-8") as f:
                json.dump({"in_recovery": self._in_recovery,
                           "parked": sorted(self._parked)}, f)
        except OSError:
            pass                        # persistence is best-effort, never fatal

    def _restore_from(self, ctx):
        """On the first tick after a restart, re-adopt an in-flight recovery episode
        so the parked/recovery grouping survives restarts."""
        st = self._pending_state
        self._pending_state = None
        # Preferred: a saved state file — keep the parked tickets still open.
        if st and st.get("in_recovery"):
            live = {p.ticket for p in ctx.positions}
            keep = {int(t) for t in (st.get("parked") or []) if int(t) in live}
            if keep:
                self._parked = keep
                self._in_recovery = True
                return
        # Fallback: no valid saved state but an OVERSIZED basket is already open
        # (first deploy of persistence onto an in-flight episode, or a state file
        # lost). Infer the grouping: the OLDEST max_trades legs are the parked
        # basket, the rest are the recovery group. (For this strategy a basket only
        # exceeds max_trades during recovery, so this is safe.)
        max_trades = self._p("max_trades", "MAX_TRADES")
        if len(ctx.positions) > max_trades:
            by_age = sorted(ctx.positions,
                            key=lambda p: (getattr(p, "time", 0) or 0, p.ticket))
            self._parked = set(p.ticket for p in by_age[:max_trades])
            self._in_recovery = True
            self._save_state()

    def request_recovery_burst(self, n=1):
        """Manual 'Add recovery burst': arm a single recovery burst. It opens on the
        next tick(s) ONLY while a basket is parked and the entry guards pass, so the
        guards (support/room + RSI) gate manual recovery legs too. Ignored when not
        parked (there is nothing to recover)."""
        if self._in_recovery:
            self._pending_recovery = True

    def _reset_recovery(self):
        self._in_recovery = False
        self._parked = set()
        self._closing_recovery = False
        self._pending_recovery = False
        self._reset_trail_norm()
        self._reset_trail_recov()
        self._save_state()

    def _reset_trail_norm(self):
        self._norm_peak = 0.0
        self._norm_armed = False

    def _reset_trail_recov(self):
        self._recov_peak = 0.0
        self._recov_armed = False

    def _hit_target(self, pnl, target, peak_attr, armed_attr):
        """True when a basket should close for profit (ARM / FLOOR / GIVEBACK trail).

        trail_giveback <= 0 -> plain fixed target (close at pnl >= target).

        trail_giveback > 0:
          * ARM once peak profit reaches trail_arm. Armed -> close when profit gives
            back trail_giveback from its peak (ride the winners).
          * PRE-ARM FLOOR: if peak reached trail_floor but not the arm, close when
            profit fades back to the floor (lock the floor instead of giving it back).
          * Peak below the floor -> no lock yet, keep holding (ride up).
        The arm/giveback/floor are read from config (BASKET_TRAIL_*), so the
        dashboard/overview can tune them live (per instance or fleet-wide); the class
        attrs are the fallback defaults. BASKET_TRAIL_ENABLED off -> fixed target."""
        cfg = self.config
        if not bool(getattr(cfg, "BASKET_TRAIL_ENABLED", True)):
            return pnl >= target                      # trailing OFF -> flat target take
        give = float(getattr(cfg, "BASKET_TRAIL_GIVEBACK",
                             getattr(self, "trail_giveback", 0.0)) or 0.0)
        if give <= 0:
            return pnl >= target
        arm   = float(getattr(cfg, "BASKET_TRAIL_ARM", None)
                      or getattr(self, "trail_arm", None) or target)
        floor = float(getattr(cfg, "BASKET_TRAIL_FLOOR",
                              getattr(self, "trail_floor", 0.0)) or 0.0)
        if pnl > getattr(self, peak_attr):
            setattr(self, peak_attr, pnl)
        peak = getattr(self, peak_attr)
        if not getattr(self, armed_attr) and peak >= arm:
            setattr(self, armed_attr, True)
        if getattr(self, armed_attr):                 # armed: trail the peak
            return (peak - pnl) >= give
        if floor > 0 and peak >= floor:               # pre-arm floor lock
            return pnl <= floor
        return False

    def _t_recovery(self):
        v = getattr(self, "recovery_target", None)
        return v if v is not None else self._p("profit_target", "PROFIT_TARGET")

    def _t_parked(self):
        v = getattr(self, "parked_target", None)
        return v if v is not None else self._p("profit_target", "PROFIT_TARGET")

    def ui_state(self, ctx):
        """Live parked-vs-recovery breakdown for the dashboard, so the recovery
        scalps are visible while the stuck basket is still parked."""
        if not self._in_recovery or ctx.count == 0:
            return {"recovery_active": False}
        parked = [p for p in ctx.positions if p.ticket in self._parked]
        recov = [p for p in ctx.positions if p.ticket not in self._parked]
        return {
            "recovery_active": True,
            "parked_count": len(parked),
            "parked_pnl": round(sum(p.profit for p in parked), 2),
            "parked_target": round(self._t_parked(), 2),
            "recovery_count": len(recov),
            "recovery_pnl": round(sum(p.profit for p in recov), 2),
            "recovery_target": round(self._t_recovery(), 2),
            "recovery_banked": round(getattr(ctx, "realized", 0.0) or 0.0, 2),
            "recovery_legs": int(self.recovery_legs),   # burst size for manual add
        }

    def evaluate(self, ctx):
        # First tick after a (re)start: re-adopt any saved recovery episode so the
        # parked/recovery grouping survives restarts.
        if not self._restored:
            self._restored = True
            self._restore_from(ctx)

        # Flat -> no recovery context; open normally (confirm / window / burst), but
        # VETO the open if an entry guard blocks it (support/room + RSI exhaustion).
        if ctx.count == 0:
            self._reset_recovery()
            d = super().evaluate(ctx)
            if d.kind == Decision.OPEN:
                blocked, why = self._guard_block(ctx, d.direction)
                if blocked:
                    getattr(self, "log", lambda _m: None)(
                        f"SKIP {d.direction} @ {ctx.mid:.3f} — {why}")
                    return Decision.hold(f"{d.direction} open skipped — {why}")
            return d

        target = self._p("profit_target", "PROFIT_TARGET")
        stop = self._p("basket_stop", "BASKET_STOP")

        # 1) Combined catastrophe stop (always, both groups together).
        if ctx.total <= stop:
            self._reset_recovery()
            return Decision.close("stop")

        # 2) Finish closing the recovery group once decided — BURST (all at once).
        #    Retries any stragglers next tick if a close didn't fill.
        if self._closing_recovery:
            recov = [p for p in ctx.positions if p.ticket not in self._parked]
            if recov:
                return Decision.close_many([p.ticket for p in recov], "recovery scalp +")
            self._closing_recovery = False     # recovery group flat -> reopen next
            self._reset_trail_recov()          # next recovery group trails fresh

        # 3) NORMAL mode: close whole basket at target (or trail it); PARK if it sinks.
        if not self._in_recovery:
            if self._hit_target(ctx.pnl, target, "_norm_peak", "_norm_armed"):
                return Decision.close("target")
            if ctx.pnl <= self.recovery_trigger:
                self._in_recovery = True
                self._parked = set(p.ticket for p in ctx.positions)
                self._reset_trail_norm()    # normal basket is now parked
                self._reset_trail_recov()   # fresh recovery group
                self._save_state()      # persist so a restart resumes this episode
                # fall through into recovery handling this same tick
            else:
                # normal top-up of the first basket (parent fills to max_trades)
                max_trades = self._p("max_trades", "MAX_TRADES")
                if ctx.count < max_trades:
                    return Decision.add(ctx.direction, self.lot_for(ctx.count + 1))
                return Decision.hold(f"holding {ctx.count} (waiting for target)")

        # 4) RECOVERY mode: parked group waits; recovery group scalps.
        parked = [p for p in ctx.positions if p.ticket in self._parked]
        recov = [p for p in ctx.positions if p.ticket not in self._parked]
        if not parked:                           # parked gone -> back to normal
            self._reset_recovery()
            return Decision.hold("recovery ended")

        parked_pnl = sum(p.profit for p in parked)
        recov_pnl = sum(p.profit for p in recov)
        direction = ctx.direction

        # Whole-episode GREEN exit on the COMBINED net = floating of parked +
        # recovery PLUS banked recovery scalps this episode (ctx.total). This
        # credits the banked scalps toward the parked basket's loss — i.e. "the
        # recovery has recovered the stuck basket's loss, net green" -> close
        # EVERYTHING and start fresh.
        # (Previously the PARKED legs alone had to float back to +target, which
        # ignored banked scalps, so the episode could sit open while already net
        # green: the dashboard's Combined P&L read positive but nothing closed.)
        if ctx.total >= self._t_parked():
            self._reset_recovery()
            return Decision.close("recovered")

        # Recovery sub-basket cycle: BURST-fill -> harvest at +target -> reopen.
        # Hard cap on TOTAL concurrent legs (parked + recovery) — never exceeded,
        # even on a restart that re-adopts an oversized basket.
        max_trades = self._p("max_trades", "MAX_TRADES")
        cap = max_trades + int(self.recovery_legs)
        if recov:
            if self._hit_target(recov_pnl, self._t_recovery(),
                                 "_recov_peak", "_recov_armed"):
                self._closing_recovery = True
                return Decision.close_many([p.ticket for p in recov], "recovery scalp +")
            # top up any legs the burst under-filled (respecting the hard cap)
            want = min(int(self.recovery_legs) - len(recov), cap - ctx.count)
            if want > 0:
                return Decision.add(direction, self.lot_for(ctx.count + 1),
                                    burst=want)
            return Decision.hold(
                f"parked {parked_pnl:+.0f} / recovery riding {recov_pnl:+.1f}")
        # No recovery legs open. Opening a fresh recovery BURST is MANUAL: only on a
        # click ("Add recovery burst" -> _pending_recovery) unless recovery_auto_open
        # is True. And it is gated by the SAME entry guards as a new basket.
        if not (self.recovery_auto_open or self._pending_recovery):
            return Decision.hold(f"parked {parked_pnl:+.0f} (click Add recovery to scalp)")
        blocked, why = self._guard_block(ctx, direction)
        if blocked:
            getattr(self, "log", lambda _m: None)(
                f"recovery {direction} held @ {ctx.mid:.3f} — {why}")
            return Decision.hold(f"parked {parked_pnl:+.0f} (recovery held — {why})")
        want = min(int(self.recovery_legs), cap - ctx.count)
        if want <= 0:
            self._pending_recovery = False
            return Decision.hold(f"parked {parked_pnl:+.0f} (leg cap {cap} reached)")
        self._pending_recovery = False          # consume the manual request
        self._reset_trail_recov()               # fresh recovery group trails clean
        return Decision.add(direction, self.lot_for(ctx.count + 1), burst=want)
