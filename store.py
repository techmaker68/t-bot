"""
store.py — persists closed baskets ("trade rounds") to disk so stats survive
restarts, and computes summary statistics.

Each record = ONE basket that opened, (maybe) gridded, and then closed. That is
the unit your strategy cares about (each basket targets +$1). Stored as JSON at
data/trades.json. Writes are atomic (write temp file, then replace).
"""

import os
import re
import time
import json
import shutil
import threading

# Per-instance data dir comes from config (keyed off BOT_INSTANCE). Falls back
# to the local data/ folder if config can't be imported for any reason, so this
# module stays usable standalone.
try:
    import config as _config
    DATA_DIR = _config.DATA_DIR
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
TRADES_FILE = os.path.join(DATA_DIR, "trades.json")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")

# Reentrant lock: append_trade() holds it AND calls load_trades(), and every
# reader (dashboard) also takes it. This serializes reads against the write's
# os.replace(), which is what prevents the Windows "Access is denied" race that
# used to crash the engine when a read landed mid-replace.
_lock = threading.RLock()

# In-memory cache of the parsed trades, keyed by the file's (mtime_ns, size).
# load_trades() runs on every dashboard poll AND every engine stats update; without
# this it re-reads + re-parses the whole JSON each time, which is the main cause of
# slow trade-data loading as the history grows. Invalidated automatically whenever
# the file changes (append/clear bump mtime), so readers always see fresh data.
_cache = {"key": None, "data": None}


def _ensure_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def load_trades():
    """Return the list of stored trade rounds (oldest first). [] if none.

    Cached by the file's (mtime_ns, size): repeated reads between basket closes
    return the in-memory list without touching disk or re-parsing JSON. Callers must
    treat the result as READ-ONLY (append_trade copies before mutating).
    """
    with _lock:
        try:
            stt = os.stat(TRADES_FILE)
            key = (stt.st_mtime_ns, stt.st_size)
        except OSError:                       # file missing
            _cache["key"] = None
            _cache["data"] = None
            return []
        if _cache["data"] is not None and _cache["key"] == key:
            return _cache["data"]
        try:
            with open(TRADES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return _cache["data"] if _cache["data"] is not None else []
        _cache["key"] = key
        _cache["data"] = data
        return data


def append_trade(record):
    """Append one trade round, assign an incremental id, save atomically.

    Never raises: on Windows the final os.replace can transiently fail if an
    antivirus/indexer/other handle holds the file, so we retry a few times and,
    if it still fails, fall back to a direct write. Persistence must not be able
    to crash the trading loop.
    """
    with _lock:
        trades = list(load_trades())          # copy: never mutate the cached list
        record["id"] = (max((t.get("id", 0) for t in trades), default=0) + 1)
        trades.append(record)
        _ensure_dir()
        payload = json.dumps(trades, indent=2)
        tmp = TRADES_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(payload)
            last_err = None
            for attempt in range(5):
                try:
                    os.replace(tmp, TRADES_FILE)
                    last_err = None
                    break
                except PermissionError as e:      # WinError 5, transient lock
                    last_err = e
                    time.sleep(0.2 * (attempt + 1))
            if last_err is not None:
                # Fallback: overwrite in place (not atomic, but saves the data).
                with open(TRADES_FILE, "w", encoding="utf-8") as f:
                    f.write(payload)
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except OSError:
                    pass
        except OSError:
            # Give up on persisting this one record rather than crash.
            pass
    return record


def backup_trades(reason=None):
    """Snapshot the current trades file into data/backups/ as a timestamped COPY.

    A copy, NOT a move: the live trades.json (and the dashboard's running stats)
    is left intact, and every backup accumulates a full point-in-time history for
    later analysis. Returns the backup path, or None if there was nothing to back
    up or the copy failed. Never raises (must not be able to crash a shutdown).
    """
    with _lock:
        if not os.path.exists(TRADES_FILE):
            return None
        try:
            os.makedirs(BACKUP_DIR, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            tag = ("-" + re.sub(r"[^A-Za-z0-9]+", "", reason)) if reason else ""
            dest = os.path.join(BACKUP_DIR, f"trades-{stamp}{tag}.json")
            # If two backups land in the same second, keep both.
            n = 1
            while os.path.exists(dest):
                dest = os.path.join(BACKUP_DIR, f"trades-{stamp}{tag}-{n}.json")
                n += 1
            shutil.copy2(TRADES_FILE, dest)
            return dest
        except OSError:
            return None


def clear_trades(backup=True):
    """Empty the trades file so stats start fresh. Backs up the current file first
    (a timestamped copy in data/backups/) unless backup=False or there's nothing to
    back up. Returns the number of trade rounds that were cleared. Never raises.
    """
    with _lock:
        existing = load_trades()
        n = len(existing)
        if backup and existing:
            backup_trades("clear")
        _ensure_dir()
        tmp = TRADES_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("[]")
            os.replace(tmp, TRADES_FILE)
        except OSError:
            try:                                   # fallback: overwrite in place
                with open(TRADES_FILE, "w", encoding="utf-8") as f:
                    f.write("[]")
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
        return n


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
