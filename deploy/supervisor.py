#!/usr/bin/env python3
"""
deploy/supervisor.py — boot launcher + auto-deploy watcher for the XAU scalper bot.

Runs on the Windows VPS (registered as a Scheduled Task at LOG ON by
deploy/setup_autodeploy.ps1). It:

  * launches run_instances.py (the whole fleet: one dashboard per account + the
    overview) and keeps it alive (the deploy controls live in the overview's
    "Auto-Deploy" section, so no extra process/port is needed);
  * polls `git` on an interval; when the tracked branch has new commits it does a
    STATE-PRESERVING redeploy:
        1. capture each instance's running/paused state (GET /api/status)
        2. stop the fleet process-tree (taskkill /T)
        3. git pull  (stash-safe, so server-local config.py edits survive)
        4. pip install  (only if requirements.txt changed)
        5. relaunch the fleet
        6. resume ONLY the instances that were running (re-apply pause) — if
           auto_resume is on. Instances that were stopped stay stopped.

NEVER trades. It only (re)starts processes and calls the local dashboard API.
Toggles live in data/deploy_config.json (written by the overview's Auto-Deploy
section); they are re-read every tick so you can pause auto-deploy / auto-resume
without a restart.
"""
import os
import sys
import json
import time
import base64
import hashlib
import datetime
import socket
import subprocess
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                 # repo root
sys.path.insert(0, ROOT)

DATA          = os.path.join(ROOT, "data")
LOGFILE       = os.path.join(HERE, "deploy.log")
STATE_FILE    = os.path.join(DATA, "deploy_state.json")
CFG_FILE      = os.path.join(DATA, "deploy_config.json")
CFG_EXAMPLE   = os.path.join(HERE, "deploy_config.example.json")
TRIGGER_FILE  = os.path.join(DATA, "deploy_trigger")
FAILED_FILE   = os.path.join(DATA, "deploy_failed.json")
INSTANCES     = os.path.join(ROOT, "instances.json")
REQ_FILE      = os.path.join(ROOT, "requirements.txt")
PY            = sys.executable                # the venv python running this supervisor

DEFAULT_CFG = {"auto_deploy_enabled": True, "auto_resume": True,
               "poll_seconds": 60, "branch": "main"}

# Single-instance lock: the supervisor binds this loopback port on startup. A second
# supervisor (orphan, double logon, restart-on-failure race, manual start — any cause)
# fails to bind and exits immediately, BEFORE launching a fleet. This makes a second
# fleet impossible by construction, without one supervisor ever killing another.
# Port is deliberately BELOW Windows' ephemeral range (49152+) so a transient localhost
# connection can never be squatting on it at startup; nothing else binds/listens here.
SINGLE_INSTANCE_PORT = 48567
_lock_sock = None

_children = {}   # role -> subprocess.Popen  (role: "fleet")
_MAX_LOG = 2_000_000   # bytes; trim the deploy log to the last ~1000 lines past this


# ─────────────────────────── helpers ───────────────────────────
def log(msg):
    line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        os.makedirs(DATA, exist_ok=True)
        if os.path.exists(LOGFILE) and os.path.getsize(LOGFILE) > _MAX_LOG:
            with open(LOGFILE, encoding="utf-8", errors="replace") as f:
                keep = f.readlines()[-1000:]
            with open(LOGFILE, "w", encoding="utf-8") as f:
                f.writelines(keep)
        with open(LOGFILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        if os.path.exists(CFG_FILE):
            cfg.update(json.load(open(CFG_FILE, encoding="utf-8")))
        else:                                 # first run: seed the per-server file
            os.makedirs(DATA, exist_ok=True)
            json.dump(cfg, open(CFG_FILE, "w", encoding="utf-8"), indent=2)
            log(f"seeded {CFG_FILE}")
    except Exception as e:
        log(f"config read error ({e!r}) — using defaults")
    return cfg


def dashboard_password():
    """Read the (optional) shared dashboard password fresh from config.py so the
    supervisor can authenticate its own local API calls. Never logged."""
    try:
        import importlib
        import config as _c
        importlib.reload(_c)
        return (getattr(_c, "DASHBOARD_PASSWORD", "") or "").strip()
    except Exception:
        return ""


def read_instances():
    try:
        d = json.load(open(INSTANCES, encoding="utf-8"))
        return d.get("instances", []), int(d.get("overview_port", 4999))
    except Exception as e:
        log(f"instances.json read error: {e!r}")
        return [], 4999


def api(port, path, method="GET", timeout=5):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)
    pw = dashboard_password()
    if pw:
        req.add_header("Authorization",
                       "Basic " + base64.b64encode(f"auto:{pw}".encode()).decode())
    if method == "POST":
        req.data = b""
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode()
    try:
        return json.loads(body)
    except Exception:
        return {"raw": body}


def wait_api(port, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        try:
            api(port, "/api/status", timeout=3)
            return True
        except Exception:
            time.sleep(2)
    return False


# ─────────────────────────── state capture / restore ───────────────────────────
def capture_state(reason=""):
    insts, _ = read_instances()
    prev = {}
    try:
        prev = json.load(open(STATE_FILE, encoding="utf-8")).get("instances", {})
    except Exception:
        pass
    state = {}
    for it in insts:
        port, name = it.get("port"), it.get("name")
        key = str(port)
        try:
            resp = api(port, "/api/status")
            # /api/status returns {"status": {...}, "logs": [...]} — the running/paused
            # flags live UNDER "status" (same as overview.py reads them). Reading the
            # outer dict made every instance look stopped.
            st = resp.get("status", {}) if isinstance(resp, dict) else {}
            state[key] = {"name": name,
                          "running": bool(st.get("running")),
                          "paused": bool(st.get("paused", False))}
        except Exception:
            # unreachable (busy / mid-restart): carry forward the last known value
            # instead of wiping it, so a later reboot still resumes a running instance
            p = prev.get(key, {})
            state[key] = {"name": name, "running": p.get("running"),
                          "paused": p.get("paused"), "stale": True}
    try:
        json.dump({"captured": datetime.datetime.now().isoformat(timespec="seconds"),
                   "instances": state}, open(STATE_FILE, "w", encoding="utf-8"), indent=2)
    except Exception as e:
        log(f"state write error: {e!r}")
    summary = ", ".join(
        f"{v['name']}={'run' if v['running'] else ('?' if v['running'] is None else 'stop')}"
        f"{'/paused' if v.get('paused') else ''}" for v in state.values())
    log(f"captured state{(' ('+reason+')') if reason else ''}: {summary or '(none)'}")
    return state


def restore_state(cfg):
    if not cfg.get("auto_resume", True):
        log("auto_resume OFF — all instances left flat (press START yourself).")
        return
    try:
        state = json.load(open(STATE_FILE, encoding="utf-8")).get("instances", {})
    except Exception:
        log("no saved state to restore — instances left flat.")
        return
    for port, v in state.items():
        if not v.get("running"):              # was stopped (or unknown) -> leave flat
            continue
        if not wait_api(int(port)):
            log(f"{v['name']}: dashboard did not come up in time — NOT resuming.")
            continue
        try:
            if v.get("paused"):               # stage pause first so it starts paused
                api(int(port), "/api/pause/on", "POST")
            api(int(port), "/api/start", "POST")
            log(f"{v['name']}: resumed{' (paused)' if v.get('paused') else ''}.")
        except Exception as e:
            log(f"{v['name']}: resume failed: {e!r}")


# ─────────────────────────── process management ───────────────────────────
def launch(role, argv):
    p = subprocess.Popen([PY] + argv, cwd=ROOT)
    _children[role] = p
    log(f"launched {role} (pid {p.pid}): {' '.join(argv)}")
    return p


def tree_kill(pid):
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


def kill_stale_fleet():
    """Tree-kill any fleet processes (run_instances/dashboard/overview) launched with
    THIS repo's python that we don't currently own. A supervisor restart (crash +
    Task-Scheduler relaunch, with no reboot) leaves the previous supervisor's fleet
    running as orphans — without this, we'd start a SECOND fleet and two engines would
    fight over the same ports / MT5 account. Scoped to our interpreter path + the fleet
    script names so it never touches unrelated python. Windows-only (PowerShell/CIM).

    NOTE: deliberately does NOT sweep other supervisor.py processes. Having a supervisor
    kill peer supervisors is race-prone: with Task-Scheduler restart-on-failure + manual
    starts, two can start close together and kill EACH OTHER, leaving nothing running.
    Exactly one supervisor is enforced by the scheduled task (MultipleInstances=IgnoreNew);
    duplicates only come from manual mis-starts, which are cleaned up operationally."""
    pat = r"run_instances\.py|dashboard\.py|overview\.py"
    pyq = PY.replace("'", "''")                 # literal, for -Contains (handles backslashes)
    ps = (
        "$ids = Get-CimInstance Win32_Process | Where-Object { "
        f"$_.CommandLine -and ($_.CommandLine -match '{pat}') "
        f"-and $_.CommandLine.Contains('{pyq}') }} "
        "| Select-Object -ExpandProperty ProcessId; "
        "foreach ($id in $ids) { taskkill /PID $id /T /F | Out-Null }; "
        "if ($ids) { 'killed ' + ($ids -join ',') }"
    )
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=45)
        out = (r.stdout or "").strip()
        if out:
            log("stale-fleet sweep: " + out)
    except Exception as e:
        log(f"stale-fleet sweep error: {e!r}")


def stop_fleet():
    p = _children.get("fleet")
    if p and p.poll() is None:
        tree_kill(p.pid)
        log(f"stopped fleet tree (pid {p.pid})")
    _children.pop("fleet", None)
    kill_stale_fleet()                          # sweep any orphaned children too


def ensure_fleet():
    """Launch run_instances.py if it isn't alive. Returns True if (re)launched."""
    p = _children.get("fleet")
    if p is None or p.poll() is not None:
        launch("fleet", ["run_instances.py"])
        return True
    return False


# ─────────────────────────── git / deps ───────────────────────────
def git(*args, timeout=180):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                          text=True, timeout=timeout)


def req_hash():
    try:
        return hashlib.md5(open(REQ_FILE, "rb").read()).hexdigest()
    except Exception:
        return ""


def remote_ahead(branch):
    git("fetch", "origin", branch)
    local = git("rev-parse", "HEAD").stdout.strip()
    remote = git("rev-parse", f"origin/{branch}").stdout.strip()
    return (bool(local) and bool(remote) and local != remote), local, remote


def _pop_or_recover(clean_ref):
    """Pop the autodeploy stash. On a CLEAN pop, keep the server-local edits. On a
    CONFLICT, discard the conflicted application, hard-reset to `clean_ref` (a known-good
    commit / HEAD) and DROP the stash — so the tree never runs with `<<<<<<<` markers and
    the leftover stash can't leak into the next deploy. The pushed version wins; keep
    machine-specific settings in data/settings.json (gitignored) to avoid the collision."""
    rp = git("stash", "pop")
    if rp.returncode == 0:
        log("restored server-local edits (stash pop)")
        return True
    log("WARNING stash-pop CONFLICT — server-local edits collided with the update and were "
        "DISCARDED (pushed version wins); keep machine settings in data/settings.json. "
        + rp.stderr.strip()[:150])
    git("reset", "--hard", clean_ref)
    git("stash", "drop")
    return False


def pull_safe(branch):
    """git pull --ff-only, protecting any server-local tracked edits (config.py) by
    stashing around it. Returns True on a clean fast-forward."""
    stashed = False
    if git("status", "--porcelain").stdout.strip():
        r = git("stash", "push", "-m", "autodeploy-local")
        stashed = r.returncode == 0 and "No local changes" not in (r.stdout + r.stderr)
        log("stashed server-local edits before pull" if stashed else "nothing to stash")
    r = git("pull", "--ff-only", "origin", branch)
    ok = r.returncode == 0
    log("git pull: " + ((r.stdout.strip() or r.stderr.strip()).splitlines() or [""])[-1][:200])
    if stashed:
        _pop_or_recover("HEAD")          # HEAD is now the just-pulled commit
    return ok


def pip_install():
    log("requirements.txt changed — installing deps")
    r = subprocess.run([PY, "-m", "pip", "install", "-r", "requirements.txt"],
                       cwd=ROOT, capture_output=True, text=True, timeout=900)
    tail = (r.stdout.strip().splitlines()[-1:] or r.stderr.strip().splitlines()[-1:] or [""])[0]
    log("pip: " + tail[:200])


# ─────────────────────────── health check / rollback ───────────────────────────
def health_ok(timeout=90):
    """Every instance dashboard must answer /api/status (it imports config + the
    strategy, so a broken deploy fails here). Returns (ok, [names not responding])."""
    insts, _ = read_instances()
    bad = [it["name"] for it in insts if not wait_api(it["port"], timeout=timeout)]
    return (not bad), bad


def failed_sha():
    try:
        return json.load(open(FAILED_FILE, encoding="utf-8")).get("bad")
    except Exception:
        return None


def mark_failed(sha, reason):
    try:
        json.dump({"bad": sha, "reason": reason,
                   "at": datetime.datetime.now().isoformat(timespec="seconds")},
                  open(FAILED_FILE, "w", encoding="utf-8"), indent=2)
    except Exception:
        pass


def clear_failed():
    try:
        os.remove(FAILED_FILE)
    except FileNotFoundError:
        pass
    except Exception:
        pass


def checkout(sha):
    """Hard-reset the working tree to `sha`, protecting server-local edits (stash)."""
    stashed = False
    if git("status", "--porcelain").stdout.strip():
        r = git("stash", "push", "-m", "rollback-local")
        stashed = r.returncode == 0 and "No local changes" not in (r.stdout + r.stderr)
    git("reset", "--hard", sha)
    if stashed:
        _pop_or_recover(sha)             # on conflict: reset back to `sha`, drop the stash


# ─────────────────────────── deploy ───────────────────────────
def deploy(cfg, old, new):
    same = (old == new)
    log(f"==== DEPLOY {old[:7]} -> {new[:7]} ====" if not same
        else f"==== RESTART in place @ {old[:7]} ====")
    capture_state("pre-deploy")
    before = req_hash()
    stop_fleet()
    time.sleep(2)
    if not same:
        if not pull_safe(cfg["branch"]):
            log("pull did NOT fast-forward (diverged?) — relaunching current code; fix on server.")
            ensure_fleet()
            restore_state(cfg)
            return
    if req_hash() != before:
        pip_install()
    ensure_fleet()

    healthy, bad = health_ok()
    if healthy:
        restore_state(cfg)
        clear_failed()
        log("==== DEPLOY ok ====")
        return

    # unhealthy: roll back to the previous commit (unless this was a same-commit restart)
    log(f"HEALTH CHECK FAILED — not responding: {', '.join(bad)}")
    if same:
        log("restart-in-place is unhealthy and there is nothing to roll back to — leaving as is.")
        restore_state(cfg)
        return
    log(f"ROLLING BACK {new[:7]} -> {old[:7]}")
    stop_fleet()
    time.sleep(2)
    rb_before = req_hash()
    checkout(old)
    if req_hash() != rb_before:
        pip_install()
    ensure_fleet()
    h2, b2 = health_ok()
    restore_state(cfg)
    mark_failed(new, "health check failed: " + ",".join(bad))
    log(f"==== ROLLED BACK to {old[:7]} "
        f"({'healthy again' if h2 else 'STILL UNHEALTHY: ' + ','.join(b2)}); "
        f"holding until a newer commit is pushed ====")


def acquire_single_instance_lock():
    """Bind a loopback port so only ONE supervisor can run. If another already holds it,
    log and exit(0) cleanly — before launching anything — so we never get two fleets."""
    global _lock_sock
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
        s.listen(1)
    except OSError:
        log(f"another supervisor already holds the single-instance lock "
            f"(127.0.0.1:{SINGLE_INSTANCE_PORT}); exiting so we never run two.")
        sys.exit(0)
    _lock_sock = s                            # keep a ref for process lifetime (don't GC/close)


def main():
    log("supervisor starting")
    acquire_single_instance_lock()            # refuse to be the second supervisor
    kill_stale_fleet()                        # clear any fleet left by a previous supervisor
    cfg = load_cfg()
    if ensure_fleet():                        # first launch on boot
        restore_state(cfg)                    # resume last-known state after a reboot
    last_snapshot = 0.0
    held = None                               # a rolled-back commit we won't retry
    while True:
        cfg = load_cfg()
        if ensure_fleet():                    # fleet crashed -> relaunched
            log("fleet had exited — relaunched; restoring state")
            restore_state(cfg)

        trig = os.path.exists(TRIGGER_FILE)
        if trig:
            try:
                os.remove(TRIGGER_FILE)
            except Exception:
                pass

        if cfg.get("auto_deploy_enabled", True) or trig:
            try:
                ahead, local, remote = remote_ahead(cfg.get("branch", "main"))
                if trig:                              # manual "Deploy now" = user override
                    clear_failed(); held = None
                    log("manual deploy trigger")
                    deploy(cfg, local, remote)        # pull if ahead, else restart in place
                elif ahead:
                    if remote == failed_sha():        # this exact commit already failed + rolled back
                        if held != remote:
                            log(f"holding: commit {remote[:7]} failed its last deploy and was "
                                f"rolled back — waiting for a newer push.")
                            held = remote
                    else:
                        clear_failed(); held = None
                        deploy(cfg, local, remote)
            except Exception as e:
                log(f"deploy-check error: {e!r}")

        # periodically snapshot running/paused so a plain reboot resumes correctly
        if time.time() - last_snapshot > 120:
            try:
                capture_state()
            except Exception:
                pass
            last_snapshot = time.time()

        time.sleep(max(15, int(cfg.get("poll_seconds", 60))))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("supervisor stopped (Ctrl-C)")
    except Exception as e:
        log(f"supervisor FATAL: {e!r}")
        raise
