"""
strategies package — registry of available strategies.

Add a new strategy: create strategies/<name>.py with a Strategy subclass, then
import it here and add it to _STRATEGY_CLASSES. Select it with STRATEGY in
config.py (use the class's `key`).

NOTE: grid_trend.py / entry_guards.py are NOT registered here — they are base
classes / mixins the basket-scalp strategies inherit from, not standalone
strategies. The older grid/hedge/pullback strategies were removed; only the
basket-scalp family is maintained.
"""

from .base import Strategy, Decision, Context      # re-exported for convenience
from .grid_basket_scalp import GridBasketScalp
from .grid_basket_scalp_ma200 import GridBasketScalpMA200
from .grid_basket_scalp_ma210 import GridBasketScalpMA210
from .grid_basket_scalp_hybrid import GridBasketScalpHybrid
from .grid_basket_scalp_ma210_hybrid import GridBasketScalpMA210Hybrid
from .grid_basket_scalp_recovery import GridBasketScalpRecovery
from .grid_basket_scalp_layered import GridBasketScalpLayered
from .grid_basket_scalp_layered_pd import GridBasketScalpLayeredPD
from .grid_basket_scalp_engulf_recovery import GridBasketScalpEngulfRecovery
from .grid_basket_scalp_supertrend import GridBasketScalpSupertrend
from .grid_basket_scalp_structure import GridBasketScalpStructure
from .grid_basket_scalp_layered_swing import GridBasketScalpLayeredSwing
from .grid_basket_scalp_layered_swing_flip import GridBasketScalpLayeredSwingFlip
from .grid_basket_scalp_ma_cross import GridBasketScalpMaCross
from .grid_range_scalp_break import GridRangeScalpBreak
from .grid_range_scalp_ma import GridRangeScalpMa
from .grid_range_scalp_break_v2 import GridRangeScalpBreakV2
from .grid_range_scalp_ma_v2 import GridRangeScalpMaV2
from .grid_recent_range_scalp import GridRecentRangeScalp
from .basket_scalp_ema_pullback import BasketScalpEmaPullback
from .basket_scalp_ema_pullback_slow import BasketScalpEmaPullbackSlow
from .regime_router import RegimeRouter
from .trend_rider import TrendRider
from .supertrend_ai import SupertrendAI
from .supertrend_ai_v2 import SupertrendAIv2
from .supertrend_ai_v3 import SupertrendAIv3
from .signal_forge import SignalForge
from .elder_ratchet import ElderRatchet
from .ai_channels import AIChannels
from .martingale_grid import MartingaleGrid
from .escalating_basket import EscalatingBasket
from .ma200_retest import MA200Retest
from .di_trend_scalp import DiTrendScalp
from .di_cross_scalp import DiCrossScalp
from .di_cross_flat import DiCrossFlat
from .di_cross_recovery import DiCrossRecovery
from .mamba_breakout import MambaBreakout
from .grid_hunter import GridHunter
from .brkscalp import BrkScalp
from .trend_pullback import TrendPullback

# All registered strategies, keyed by their `key`.
_STRATEGY_CLASSES = {
    GridBasketScalp.key: GridBasketScalp,
    GridBasketScalpMA200.key: GridBasketScalpMA200,
    GridBasketScalpMA210.key: GridBasketScalpMA210,
    GridBasketScalpHybrid.key: GridBasketScalpHybrid,
    GridBasketScalpMA210Hybrid.key: GridBasketScalpMA210Hybrid,
    GridBasketScalpRecovery.key: GridBasketScalpRecovery,
    GridBasketScalpLayered.key: GridBasketScalpLayered,
    GridBasketScalpLayeredPD.key: GridBasketScalpLayeredPD,
    GridBasketScalpEngulfRecovery.key: GridBasketScalpEngulfRecovery,
    GridBasketScalpSupertrend.key: GridBasketScalpSupertrend,
    GridBasketScalpStructure.key: GridBasketScalpStructure,
    GridBasketScalpLayeredSwing.key: GridBasketScalpLayeredSwing,
    GridBasketScalpLayeredSwingFlip.key: GridBasketScalpLayeredSwingFlip,
    GridBasketScalpMaCross.key: GridBasketScalpMaCross,
    GridRangeScalpBreak.key: GridRangeScalpBreak,
    GridRangeScalpMa.key: GridRangeScalpMa,
    GridRangeScalpBreakV2.key: GridRangeScalpBreakV2,
    GridRangeScalpMaV2.key: GridRangeScalpMaV2,
    GridRecentRangeScalp.key: GridRecentRangeScalp,
    BasketScalpEmaPullback.key: BasketScalpEmaPullback,
    BasketScalpEmaPullbackSlow.key: BasketScalpEmaPullbackSlow,
    RegimeRouter.key: RegimeRouter,
    TrendRider.key: TrendRider,
    SupertrendAI.key: SupertrendAI,
    SupertrendAIv2.key: SupertrendAIv2,
    SupertrendAIv3.key: SupertrendAIv3,
    SignalForge.key: SignalForge,
    ElderRatchet.key: ElderRatchet,
    AIChannels.key: AIChannels,
    MartingaleGrid.key: MartingaleGrid,
    EscalatingBasket.key: EscalatingBasket,
    MA200Retest.key: MA200Retest,
    DiTrendScalp.key: DiTrendScalp,
    DiCrossScalp.key: DiCrossScalp,
    DiCrossFlat.key: DiCrossFlat,
    DiCrossRecovery.key: DiCrossRecovery,
    MambaBreakout.key: MambaBreakout,
    GridHunter.key: GridHunter,
    BrkScalp.key: BrkScalp,
    TrendPullback.key: TrendPullback,
}


def get_strategy(key, config):
    """Instantiate the selected strategy, or raise a clear error."""
    cls = _STRATEGY_CLASSES.get(key)
    if cls is None:
        raise SystemExit(
            f"Unknown STRATEGY '{key}' in config.py. "
            f"Available: {sorted(_STRATEGY_CLASSES)}"
        )
    return cls(config)


def _intrinsic_burst(c):
    """A strategy's OWN default burst legs, ignoring the BASKET_BURST override.
    Reads the class attr statically so a hybrid's burst_open property isn't invoked
    (which would read the live override); falls back to its _default_basket_burst."""
    import inspect
    raw = inspect.getattr_static(c, "burst_open", None)
    if isinstance(raw, property):
        return int(getattr(c, "_default_basket_burst", 1))
    return int(raw) if isinstance(raw, (int, float)) else None


def list_strategies():
    """Metadata for all strategies (for the dashboard), incl. the shared entry
    filters each one applies (e.g. 'ADX(14)≥30 on M5') and each strategy's OWN
    default basket burst / profit target so the UI can pre-fill the universal
    override fields with the value that is actually in effect."""
    out = []
    for c in _STRATEGY_CLASSES.values():
        t = getattr(c, "profit_target", None)
        out.append({"key": c.key, "name": c.name, "description": c.description,
                    "filters": c.active_filters(),
                    "def_burst": _intrinsic_burst(c),
                    "def_target": (float(t) if isinstance(t, (int, float)) else None)})
    return out
