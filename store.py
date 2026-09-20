"""
store.py — persists closed baskets ("trade rounds") to disk so stats survive
restarts, and computes summary statistics.

Each record = ONE basket that opened, (maybe) gridded, and then closed. That is
the unit your strategy cares about (each basket targets +$1). Stored as JSON at
data/trades.json. Writes are atomic (write temp file, then replace).
"""

import os
import json
import threading

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
TRADES_FILE = os.path.join(DATA_DIR, "trades.json")
_lock = threading.Lock()


def _ensure_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def load_trades():
    """Return the list of stored trade rounds (oldest first). [] if none."""
    if not os.path.exists(TRADES_FILE):
        return []
    try:
        with open(TRADES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return []


def append_trade(record):
    """Append one trade round, assign it an incremental id, save atomically."""
    with _lock:
        trades = load_trades()
        record["id"] = (max((t.get("id", 0) for t in trades), default=0) + 1)
        trades.append(record)
        _ensure_dir()
        tmp = TRADES_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(trades, f, indent=2)
        os.replace(tmp, TRADES_FILE)
    return record


def compute_stats(trades):
    """Summary stats used by the dashboard cards and circles."""
    n = len(trades)
    wins = [t for t in trades if t["pnl"] >= 0]
    losses = [t for t in trades if t["pnl"] < 0]
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = sum(t["pnl"] for t in losses)          # negative or 0
    total = sum(t["pnl"] for t in trades)
    return {
        "count": n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round((len(wins) / n * 100), 1) if n else 0.0,
        "total_pnl": round(total, 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "avg": round(total / n, 2) if n else 0.0,
        "best": round(max((t["pnl"] for t in trades), default=0), 2),
        "worst": round(min((t["pnl"] for t in trades), default=0), 2),
        # profit factor = gross profit / |gross loss| (how much won per $ lost)
        "profit_factor": round(gross_profit / abs(gross_loss), 2) if gross_loss < 0 else None,
    }
