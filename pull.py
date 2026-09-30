"""
pull.py — ONE command to pull the server bot's latest data to THIS machine.

Usage:
    python pull.py
    python pull.py --url http://SERVER_IP:5000 --days 14

It hits the dashboard's /api/export endpoint (same password as the dashboard) and
writes everything into data/pulls/<name>/ so each account is kept SEPARATE:
    data/pulls/server/latest.json         full bundle (deals + settings + logs...)
    data/pulls/server/deals.json          real trades from MT5 (source of truth)
    data/pulls/server/account.json        which account this folder holds
    data/pulls/server/settings.json       what was actually running
    data/pulls/server/trades.json         the bot's own record (cross-check)
    data/pulls/server/backups/*.json      any trade backups
    data/pulls/server/snapshot_<ts>.json  timestamped archive of each pull

Use a different --name per account so they don't mix, e.g.:
    python pull.py --url http://SERVER_IP:5000 --name server   (the 24/7 account)
    python pull.py --url http://127.0.0.1:5000 --name local    (this machine)

Config (any of these; command-line wins, then env vars, then config.py):
    --url  / BOT_SERVER_URL       e.g. http://192.168.1.50:5000  (REQUIRED once)
    --pw   / BOT_DASH_PASSWORD    default: config.DASHBOARD_PASSWORD
    --days / BOT_EXPORT_DAYS      default: 7
    --name                        subfolder under data/pulls/ (default: server)

Requirement: this machine must be able to reach the server's dashboard URL
(the same address you open the dashboard at). If you only view it via RDP on the
server, run export_deals.py there instead and copy the folder over.
"""
import argparse
import base64
import datetime
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PULLS = os.path.join(HERE, "data", "pulls")


def _default_pw():
    try:
        import config
        return (getattr(config, "DASHBOARD_PASSWORD", "") or "").strip()
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("BOT_SERVER_URL", ""))
    ap.add_argument("--pw", default=os.environ.get("BOT_DASH_PASSWORD", _default_pw()))
    ap.add_argument("--days", default=os.environ.get("BOT_EXPORT_DAYS", "7"))
    ap.add_argument("--name", default="server", help="subfolder under data/pulls/")
    a = ap.parse_args()

    if not a.url:
        print("No server URL. Pass --url http://SERVER_IP:5000 (or set BOT_SERVER_URL).")
        sys.exit(2)

    OUT = os.path.join(PULLS, a.name)

    url = a.url.rstrip("/") + f"/api/export?days={a.days}"
    req = urllib.request.Request(url)
    if a.pw:
        tok = base64.b64encode(f"bot:{a.pw}".encode()).decode()
        req.add_header("Authorization", "Basic " + tok)
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            data = json.loads(r.read().decode())
    except Exception as e:
        print(f"PULL FAILED ({url}): {e}")
        sys.exit(1)

    os.makedirs(os.path.join(OUT, "backups"), exist_ok=True)
    _write(os.path.join(OUT, "latest.json"), data)
    for key in ("deals", "settings", "trades"):
        _write(os.path.join(OUT, key + ".json"), data.get(key))
    _write(os.path.join(OUT, "account.json"), data.get("account") or {})
    for name, content in (data.get("backups") or {}).items():
        _write(os.path.join(OUT, "backups", name), content)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    _write(os.path.join(OUT, f"snapshot_{stamp}.json"), data)

    deals = data.get("deals") or []
    closed = [d for d in deals if d.get("entry") != "IN"]
    net = sum((d.get("profit", 0) or 0) + (d.get("swap", 0) or 0)
              + (d.get("commission", 0) or 0) + (d.get("fee", 0) or 0) for d in closed)
    acc = data.get("account") or {}
    print(f"[{a.name}] OK: {len(deals)} deals ({len(closed)} closes) | net {net:+.2f} "
          f"{acc.get('currency','')} | acct {acc.get('login','?')} "
          f"({'DEMO' if acc.get('is_demo') else 'REAL'}) bal {acc.get('balance','?')} "
          f"| running={data.get('running')}")
    print(f"saved -> {OUT}")
    if data.get("deals_error"):
        print("WARNING deals_error:", data["deals_error"])


def _write(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)


if __name__ == "__main__":
    main()
