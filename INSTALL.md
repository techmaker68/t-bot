# Experimental core-only $1 target

Based on the previously supplied XAU-Hedge-Protection-Patch.

## Install
Stop the bot with no bot positions open. Back up the existing files.
Extract into C:\development\xau-scalper-bot, preserving the strategies folder.
If the previous protection patch is already installed, only strategies/hedge_breakeven.py needs replacing. engine.py and mt5_client.py are included unchanged from that patch.
Keep STRATEGY = "hedge_breakeven" and test on your hedging demo account.
Run offline tests using: python test_hedge_fix.py

## Exact change
The take-profit trigger is now the combined floating profit + swap of all original-direction core positions reaching $1.00. This is not $1 per position. Open hedges and realized hedge profits/losses do not contribute to this trigger. ALL remaining basket positions, including hedges, are requested closed. The record contains actual combined deal P&L, not an artificial +$1.

The -$15 total basket backstop retains priority, including realized hedge cash flows. Example: core +$1, closed hedges -$7.99, no open hedges => close request at roughly -$6.99 net before further execution changes. Core +$2 with total basket -$15 => backstop exit.

Target exits are labeled core_target. Logs print CORE TARGET HIT with both core floating and basket total. A core-target exit can legitimately be recorded as a loss.

Hedge arming +0.10, recovery band +0.05, unarmed stop -0.50, volume cap and re-entry logic are unchanged. The previously diagnosed repeated re-entry behavior is NOT fixed in this experimental variant, so this change isolates the requested take-profit experiment. Restart recovery remains deferred. Start flat. For an unknown basket after restart only the total backstop is active because core identity cannot be safely recovered.

## Test results and limits
22 offline mocked tests passed, including six added scenarios covering core-only target with realized hedge losses in both BUY and SELL baskets, closure of live hedges, hedge profits alone not triggering take-profit, core +0.99 below target, backstop precedence, and resetting core identity for a new basket. Existing 16 protection/accounting tests passed too.

No MT5 orders were executed. No historical performance result is claimed. September 22 terminal logs contain events rather than every observed price and position P&L, so they cannot establish the counterfactual exit time or final result under this rule. A price/tick replay for that session is required to evaluate historical results. Execution can overshoot the thresholds.
