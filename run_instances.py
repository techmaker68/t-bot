"""
run_instances.py — launch and supervise several bot instances on one machine.

Each instance is ONE dashboard.py process bound to ONE MT5 terminal / account,
on its own port, with its own data/<name>/ folder. This is how you scale to
multiple accounts: the MetaTrader5 Python library is one-connection-per-process,
so N accounts = N terminals = N processes.

SETUP (manual-attach model — recommended)
  1. Install/copy MT5 once per account into its own folder, e.g.
       C:\\MT5\\acc1\\terminal64.exe
       C:\\MT5\\acc2\\terminal64.exe
     (Exness installer, or copy the whole terminal folder. Portable installs keep
     each one's data separate.)
  2. Open each terminal and log it into its demo account. Leave them running.
  3. Copy instances.json.example to instances.json and fill in each account's
     terminal path + a unique port.
  4. Run:  python run_instances.py
     Each instance prints its dashboard URL. Open each, press START.

Stop everything with Ctrl-C (this also stops the child dashboards). Stopping a
dashboard does NOT close that account's open trades — use each dashboard's KILL
SWITCH for that first if you want to go flat.

NOTE: this starts the dashboards; it does NOT auto-start trading. Press START in
each dashboard (keeps a human in the loop before any orders are placed).
"""

import os
import sys
import json
import time
import signal
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "instances.json")


def _load():
    if not os.path.exists(CONFIG_FILE):
        sys.exit(f"Missing {CONFIG_FILE}. Copy instances.json.example to "
                 f"instances.json and fill it in.")
    with open(CONFIG_FILE, encoding="utf-8") as f:
        data = json.load(f)
    insts = data.get("instances", data if isinstance(data, list) else [])
    if not insts:
        sys.exit("instances.json has no instances.")
    # validate uniqueness of names and ports
    names, ports = set(), set()
    for it in insts:
        n, p = it.get("name"), it.get("port")
        if not n or p is None:
            sys.exit(f"Each instance needs a 'name' and 'port': {it!r}")
        if n in names:
            sys.exit(f"Duplicate instance name: {n!r}")
        if p in ports:
            sys.exit(f"Duplicate port: {p!r}")
        names.add(n); ports.add(p)
    return insts


def _env_for(it):
    env = os.environ.copy()
    env["BOT_INSTANCE"] = str(it["name"])
    env["BOT_PORT"] = str(it["port"])
    if it.get("terminal_path"):
        env["BOT_TERMINAL_PATH"] = str(it["terminal_path"])
    if it.get("host"):
        env["BOT_HOST"] = str(it["host"])
    if it.get("magic"):
        env["BOT_MAGIC"] = str(it["magic"])
    return env


def _overview_port():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            return int(json.load(f).get("overview_port", 4999))
    except Exception:
        return 4999


def _spawn_instance(it):
    p = subprocess.Popen([sys.executable, "dashboard.py"],
                         cwd=HERE, env=_env_for(it))
    print(f"  started '{it['name']}' (pid {p.pid}) on port {it['port']}"
          f" -> http://127.0.0.1:{it['port']}")
    return p


def _spawn_overview(port):
    env = os.environ.copy()
    env["BOT_OVERVIEW_PORT"] = str(port)
    p = subprocess.Popen([sys.executable, "overview.py"], cwd=HERE, env=env)
    print(f"  started OVERVIEW (pid {p.pid}) -> http://127.0.0.1:{port}")
    return p


def main():
    insts = _load()
    ov_port = _overview_port()
    print(f"Launching {len(insts)} instance(s) + overview. Ctrl-C to stop all.\n")
    # name -> {"proc":Popen, "spawn":callable} so each can be restarted in place.
    procs = {}
    for it in insts:
        procs[it["name"]] = {"proc": _spawn_instance(it),
                             "spawn": (lambda it=it: _spawn_instance(it))}
        time.sleep(1.0)   # stagger so terminals attach cleanly
    procs["__overview__"] = {"proc": _spawn_overview(ov_port),
                             "spawn": (lambda: _spawn_overview(ov_port))}
    print(f"\nOpen the overview: http://127.0.0.1:{ov_port}  "
          f"(then press START ALL). Ctrl-C here stops everything.\n")

    stopping = {"flag": False}

    def _stop(_sig, _frame):
        stopping["flag"] = True
    signal.signal(signal.SIGINT, _stop)
    try:
        signal.signal(signal.SIGTERM, _stop)
    except (ValueError, AttributeError):
        pass

    # Supervise: restart anything that exits unexpectedly.
    while not stopping["flag"]:
        time.sleep(2.0)
        for name, rec in list(procs.items()):
            if rec["proc"].poll() is not None and not stopping["flag"]:
                print(f"  '{name}' exited (code {rec['proc'].returncode}); restarting...")
                rec["proc"] = rec["spawn"]()

    print("\nStopping all processes...")
    for rec in procs.values():
        try:
            rec["proc"].terminate()
        except Exception:
            pass
    for rec in procs.values():
        try:
            rec["proc"].wait(timeout=10)
        except Exception:
            try:
                rec["proc"].kill()
            except Exception:
                pass
    print("All stopped.")


if __name__ == "__main__":
    main()
