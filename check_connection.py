"""
check_connection.py — a READ-ONLY sanity check. Places NO trades.

Run it first to confirm the bot can talk to your MT5 terminal and see gold:
    python check_connection.py

It prints your account (demo/real), the resolved gold symbol, live prices,
spread, and the trend-filter reading. If this works, bot.py will work.
"""

import config
import mt5_client as mt5c


def main():
    acc, is_demo = mt5c.connect()
    print("=" * 60)
    print(f"Account #{acc.login}   {'DEMO' if is_demo else 'REAL'}   "
          f"server={acc.server}")
    print(f"Balance: {acc.balance} {acc.currency}   Equity: {acc.equity}")
    print("=" * 60)

    symbol = mt5c.resolve_symbol()
    tick = mt5c.get_tick(symbol)
    print(f"Symbol resolved to: {symbol}")
    print(f"Bid={tick.bid}  Ask={tick.ask}  Spread=${tick.ask - tick.bid:.2f}")

    ma = mt5c.moving_average(symbol, config.TREND_MA_PERIOD)
    mid = (tick.bid + tick.ask) / 2
    if ma is not None:
        direction = "BUY (price above MA)" if mid > ma else "SELL (price below MA)"
        print(f"MA({config.TREND_MA_PERIOD}) on {config.TIMEFRAME} = {ma:.2f}  "
              f"-> trend filter would trade: {direction}")
    else:
        print("MA not ready — not enough candle history yet.")

    open_positions = mt5c.our_positions(symbol)
    print(f"Our open trades right now: {len(open_positions)}  "
          f"(basket P&L ${mt5c.basket_profit(open_positions):+.2f})")

    mt5c.shutdown()
    print("\nAll good. Connection works. Nothing was traded.")


if __name__ == "__main__":
    main()
