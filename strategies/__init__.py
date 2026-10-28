"""
strategies package — registry of available strategies.

Add a new strategy: create strategies/<name>.py with a Strategy subclass, then
import it here and add it to _STRATEGY_CLASSES. Select it with STRATEGY in
config.py (use the class's `key`).
"""

from .base import Strategy, Decision, Context      # re-exported for convenience
from .grid_trend import GridTrend
from .grid_trend_confirmed import GridTrendConfirmed
from .grid_trend_tight import GridTrendTight
from .grid_trend_progressive import GridTrendProgressive
from .grid_trend_half import GridTrendHalf
from .grid_trend_fast1h import GridTrendFast1h
from .grid_trend_fast30m import GridTrendFast30m
from .hedge_recovery import HedgeRecovery
from .hedge_breakeven import HedgeBreakeven
from .pullback_scalp import PullbackScalp
from .grid_pip_scalp import GridPipScalp
from .trend_ride import TrendRide
from .grid_trend_trail import GridTrendTrail
from .ema200_trend import EMA200Trend
from .grid_basket_scalp import GridBasketScalp
from .grid_basket_scalp_ma200 import GridBasketScalpMA200
from .grid_basket_scalp_ma210 import GridBasketScalpMA210
from .grid_basket_scalp_recovery import GridBasketScalpRecovery
from .grid_basket_scalp_layered import GridBasketScalpLayered
from .grid_basket_scalp_layered_pd import GridBasketScalpLayeredPD
from .grid_basket_scalp_engulf_recovery import GridBasketScalpEngulfRecovery
from .grid_basket_scalp_supertrend import GridBasketScalpSupertrend
from .basket_scalp_ema_pullback import BasketScalpEmaPullback
# All registered strategies, keyed by their `key`.
_STRATEGY_CLASSES = {
    GridTrend.key: GridTrend,
    GridTrendConfirmed.key: GridTrendConfirmed,
    GridTrendTight.key: GridTrendTight,
    GridTrendProgressive.key: GridTrendProgressive,
    GridTrendHalf.key: GridTrendHalf,
    GridTrendFast1h.key: GridTrendFast1h,
    GridTrendFast30m.key: GridTrendFast30m,
    HedgeRecovery.key: HedgeRecovery,
    HedgeBreakeven.key: HedgeBreakeven,
    PullbackScalp.key: PullbackScalp,
    GridPipScalp.key: GridPipScalp,
    TrendRide.key: TrendRide,
    GridTrendTrail.key: GridTrendTrail,
    EMA200Trend.key: EMA200Trend,
    GridBasketScalp.key: GridBasketScalp,
    GridBasketScalpMA200.key: GridBasketScalpMA200,
    GridBasketScalpMA210.key: GridBasketScalpMA210,
    GridBasketScalpRecovery.key: GridBasketScalpRecovery,
    GridBasketScalpLayered.key: GridBasketScalpLayered,
    GridBasketScalpLayeredPD.key: GridBasketScalpLayeredPD,
    GridBasketScalpEngulfRecovery.key: GridBasketScalpEngulfRecovery,
    GridBasketScalpSupertrend.key: GridBasketScalpSupertrend,
    BasketScalpEmaPullback.key: BasketScalpEmaPullback,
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


def list_strategies():
    """Metadata for all strategies (for the dashboard)."""
    return [{"key": c.key, "name": c.name, "description": c.description}
            for c in _STRATEGY_CLASSES.values()]
