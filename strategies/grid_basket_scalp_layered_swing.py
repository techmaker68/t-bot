"""
Strategy — "Grid Basket Scalp — Layered + Swing Guard"

Built ON TOP of the Layered Recovery strategy: the basket machinery, parking,
recovery, trailing, persistence and the existing support/RSI guards are all
inherited UNCHANGED. The ONE addition is the SWING-ROOM GUARD turned ON.

THE SWING-ROOM GUARD (see strategies/entry_guards.py)
  Don't open a FADE basket right at the adverse edge of the swing — a SELL hugging
  or through the nearest swing LOW (selling the bottom), a BUY hugging/through the
  nearest swing HIGH (buying the top). This is the #1 cause of stuck baskets: the
  basket fades the WRONG extreme and price runs against it. The guard keeps fades to
  the FAVORABLE side only (sell near highs, buy near lows). The block distance is
  ATR-scaled (swing_room_atr * ATR on a finer timeframe) so it adapts to volatility.

WHAT THE BACKTEST SHOWED (45k M5 vs plain Layered)
  It cuts the stuck baskets hard — deep-loser (<= -$20) damage dropped from ~-$28k
  to ~-$6-10k and bad days from 86% to ~40-58% at 0.8 ATR — mainly by trading ~60%
  LESS (it skips the extreme-edge entries). It does NOT create an edge (REAL PF stays
  ~0.28): like every filter, it loses LESS by trading less, it doesn't win. Use it
  when you want far fewer stuck baskets / bad days and accept fewer trades. Pair with
  a daily loss limit. Demo only, fixed 0.01 lot.

Everything else is inherited from GridBasketScalpLayered and isolated to this key;
no other strategy is affected (the guard stays OFF everywhere else).

CONFIG (class attrs; see entry_guards.py for the guard knobs)
  swing_room_atr (block distance in ATRs — 0.8 was the sweet spot; higher = stricter,
  fewer trades), swing_room_tf / swing_room_lookback / swing_room_strength, plus all
  inherited layered knobs.
"""

from .grid_basket_scalp_layered import GridBasketScalpLayered


class GridBasketScalpLayeredSwing(GridBasketScalpLayered):
    key = "grid_basket_scalp_layered_swing"
    name = "Grid Basket Scalp — Layered + Swing Guard"
    adx_min = 0   # ADX entry filter OFF (backtest: ADX HURT it, 0.95->0.89)
    description = ("Layered Recovery plus the SWING-ROOM guard: won't open a fade "
                  "basket at the adverse swing edge (no selling the low / buying the "
                  "high) — the fix for stuck baskets. Far fewer stuck baskets & bad "
                  "days, ~60% fewer trades, no added edge. Demo only.")

    # THE addition: turn the swing-room guard ON (it is OFF by default in the mixin,
    # so every other strategy is unaffected). 0.8 ATR was the backtest sweet spot;
    # raise for stricter/fewer, lower for looser/more.
    require_swing_room = True
    swing_room_atr = 0.8
    # swing_room_tf / swing_room_lookback / swing_room_strength / swing_room_atr_period
    # inherit the mixin defaults (M5, 48 bars, strength 2, ATR 14).
