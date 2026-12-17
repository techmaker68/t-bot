"""
Strategy — "Basket Scalp — EMA Pullback SLOW (15m bias / 5m trigger)"

A TUNED preset of BasketScalpEmaPullback, found by a parameter sweep (2026-10-29,
100k M1 data). Identical entry/exit LOGIC — only the knobs change — so it stays an
isolated subclass and nothing else is affected.

WHAT CHANGED FROM THE PARENT (and why, from the sweep)
  Parent (6/20 M5 bias, 1m trigger, trailing 3.5/1/2.5, max 6) was the worst risk
  profile: ~27 baskets/day, worst trade -$91, 52% loss-days, REAL PF 0.40, all 3
  walk-forward thirds negative. Stacking the sweep winners gave this preset:
    * bias_tf M5 -> M15, entry_tf M1 -> M5 : slower regime = ~11 baskets/day
      (half as many), only trend-committed setups; RAW near breakeven.
    * trailing OFF, fixed profit_target $2 : best $25/day consistency in the sweep
      (banks the small win, doesn't give it back).
    * basket_stop -12 (was -30) + max_trades 4 (was 6) : caps heat hard -> worst
      trade -$28 (was -$91), avg loss -$15 (was -$24).
    * guards KEPT ON (require_room + use_rsi): turning them off doubled the loss.
  RESULT on the sweep month: REAL PF 0.75 (vs 0.40), worst trade -$28, loss-days
  15% (vs 52%), walk-forward thirds -251/-34/-26 (near flat by the end).

HONEST STATUS
  This is the SAFEST, most consistent EMA-pullback preset we have — NOT a proven
  money-maker. It is near-breakeven, not positive (REAL PF still < 1.0). Tuning
  improved the RISK shape a lot; it did not manufacture an edge. ALWAYS pair it with
  a daily LOSS LIMIT (~ -$50) and the +$25 daily target. Demo first, fixed 0.01 lot.

Everything (bias/trigger/guards/trailing machinery) is inherited unchanged from
BasketScalpEmaPullback; only the class-attr knobs below differ.
"""

from .basket_scalp_ema_pullback import BasketScalpEmaPullback


class BasketScalpEmaPullbackSlow(BasketScalpEmaPullback):
    key = "basket_scalp_ema_pullback_slow"
    name = "Basket Scalp — EMA Pullback SLOW (15m bias / 5m trigger)"
    description = ("Tuned EMA-pullback: slower 15m bias / 5m trigger (~half the "
                  "trades), fixed +$2 target (no trail), tight -$12 stop, max 4 legs, "
                  "guards on. Far safer/steadier than the parent (worst trade -$28 vs "
                  "-$91) but near-breakeven, not profitable. Use with a daily loss "
                  "limit. Demo only.")

    # --- Slower multi-timeframe entry (half the trades, trend-committed only) ---
    bias_tf = "M15"
    entry_tf = "M5"
    # bias EMAs 8/21 were marginally better than 6/20 in the sweep; keep the parent's
    # 6/20 for the validated Config E (changing them is an easy future tweak).

    # --- Fixed small target instead of trailing (best $25/day consistency) ---
    trail_giveback = 0.0     # trailing OFF -> fixed-target mode in _manage()
    profit_target = 2.0      # close the whole basket at +$2 combined

    # --- Hard risk caps (worst trade -$28, avg loss -$15) ---
    basket_stop = -12.0      # tight catastrophe stop (parent -30)
    max_trades = 4           # fewer legs = less heat (parent 6)

    # Guards stay ON (inherited): require_room = True, use_rsi = True.

    # --- Optional chop filter (RWI), default OFF ---
    # 120d real-tick, SINGLE-LEG test: RWI flipped this preset from -$55/PF0.97 to +$82/PF1.06,
    # positive in BOTH walk-forward halves, drawdown cut ~1/3. The fast parent did NOT benefit, so
    # only this SLOW preset is wired. NOTE: the +edge showed with ONE trade per basket — to match
    # it, set Basket legs (max_trades) = 1 as well as turning this ON. Thin edge; demo only.
    chop_key   = "CHOP_PULLBACK_SLOW"
    chop_gauge = "RWI"
