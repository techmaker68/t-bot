"""
overview.py — FLEET overview + master controls for all bot instances.

Each instance (dashboard.py) is a separate process on its own port. This page
polls every instance's /api/status to show a combined view, and its buttons
FAN OUT to every instance so you can START / KILL / PAUSE / set trend / set
range / close / buy / sell across the whole fleet at once.

It reads instances.json (same file run_instances.py uses) to know the ports, and
authenticates to each instance with config.DASHBOARD_PASSWORD. Run it alongside
the instances (run_instances.py starts it automatically), or on its own:

    python overview.py        # serves on config.OVERVIEW_PORT (default 4999)

Per-instance dashboards still work independently; this is an extra control layer.
"""

import os
import json
import base64
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from flask import Flask, Response, request, jsonify

import config
import strategies

HERE = os.path.dirname(os.path.abspath(__file__))
INSTANCES_FILE = os.path.join(HERE, "instances.json")

app = Flask(__name__)


@app.before_request
def _require_password():
    pw = (getattr(config, "DASHBOARD_PASSWORD", "") or "").strip()
    if not pw:
        return
    auth = request.authorization
    if auth is None or (auth.password or "") != pw:
        return Response("Authentication required.", 401,
                        {"WWW-Authenticate": 'Basic realm="XAU Fleet Overview"'})


def _instances():
    try:
        with open(INSTANCES_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    insts = data.get("instances", data if isinstance(data, list) else [])
    return [it for it in insts if it.get("name") and it.get("port")]


def _auth_header():
    pw = (getattr(config, "DASHBOARD_PASSWORD", "") or "").strip()
    if not pw:
        return {}
    token = base64.b64encode(f"x:{pw}".encode()).decode()
    return {"Authorization": "Basic " + token}


def _call(port, path, method="GET", timeout=4, data=None):
    url = f"http://127.0.0.1:{port}{path}"
    headers = dict(_auth_header())
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, method=method, headers=headers, data=body)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode()
        return json.loads(body) if body else {}
    except Exception as e:                       # offline / timeout / 4xx
        return {"_error": str(e)}


@app.route("/api/strategies")
def fleet_strategies():
    """Strategy list for the overview's fleet strategy picker."""
    return jsonify({"strategies": strategies.list_strategies()})


# -- aggregate status --------------------------------------------------------
@app.route("/api/fleet/status")
def fleet_status():
    insts = _instances()

    def one(it):
        s = _call(it["port"], "/api/status", timeout=4)
        st = s.get("status", {}) if "_error" not in s else {}
        stats = st.get("stats") or {}
        return {
            "name": it["name"], "port": it["port"],
            "online": "_error" not in s,
            "error": s.get("_error"),
            "running": st.get("running"),
            "paused": st.get("paused"),
            "account": st.get("account"),
            "is_demo": st.get("is_demo"),
            "symbol": st.get("symbol"),
            "strategy": (st.get("strategy") or {}).get("name"),
            "strategy_key": (st.get("strategy") or {}).get("key"),
            "balance": st.get("balance"),
            "equity": st.get("equity"),
            "basket_count": st.get("basket_count"),
            "basket_pnl": st.get("basket_pnl"),
            "basket_direction": st.get("basket_direction"),
            "net_pnl": stats.get("total_pnl"),       # realized P&L from closed baskets
            # Daily P&L gate (since the PKT reset): realized vs target, and done flag.
            "daily_realized": st.get("daily_realized"),
            "daily_target": st.get("daily_target"),
            "daily_loss_limit": st.get("daily_loss_limit"),
            "daily_done": st.get("daily_done"),
            "trend": st.get("trend"),                # current signal: BUY / SELL / FLAT
            "trend_override": st.get("trend_override"),
            "basket_stop_mode": st.get("basket_stop_mode"),
            "basket_stop": st.get("basket_stop"),    # effective $ stop (None if price/off)
            "basket_stop_off": st.get("basket_stop_off"),
            "basket_stop_price": st.get("basket_stop_price"),
            "basket_stop_default": st.get("basket_stop_default"),
            "basket_stop_overridden": st.get("basket_stop_overridden"),
            "last_action": st.get("last_action"),
        }

    rows = list(ThreadPoolExecutor(max_workers=8).map(one, insts)) if insts else []
    tot_pnl = sum(r["basket_pnl"] for r in rows if isinstance(r.get("basket_pnl"), (int, float)))
    tot_net = sum(r["net_pnl"] for r in rows if isinstance(r.get("net_pnl"), (int, float)))
    tot_eq = sum(r["equity"] for r in rows if isinstance(r.get("equity"), (int, float)))
    n_run = sum(1 for r in rows if r.get("running"))
    # Fleet trend: the common signal across RUNNING instances (same symbol/strategy
    # -> they agree). "MIXED" if they disagree, "—" if none running.
    trends = {r.get("trend") for r in rows if r.get("running") and r.get("trend") in ("BUY", "SELL")}
    fleet_trend = (trends.pop() if len(trends) == 1 else ("MIXED" if trends else None))

    # Fleet run-state across ONLINE instances: each is RUNNING / PAUSED / STOPPED.
    # One shared state if they agree, else "MIXED"; None if nothing is online.
    def _row_state(r):
        if not r.get("running"):
            return "STOPPED"
        return "PAUSED" if r.get("paused") else "RUNNING"
    states = {_row_state(r) for r in rows if r.get("online")}
    fleet_state = (states.pop() if len(states) == 1 else ("MIXED" if states else None))

    # Fleet strategy across ONLINE instances: one shared name if they agree, else
    # "MIXED"; None if nothing is online.
    skeys = {r.get("strategy_key") for r in rows if r.get("online") and r.get("strategy_key")}
    snames = {r.get("strategy") for r in rows if r.get("online") and r.get("strategy")}
    fleet_strategy_key = (next(iter(skeys)) if len(skeys) == 1 else ("MIXED" if skeys else None))
    fleet_strategy = (next(iter(snames)) if len(snames) == 1 else ("MIXED" if snames else None))

    return jsonify({"instances": rows, "total_pnl": round(tot_pnl, 2),
                    "total_net": round(tot_net, 2),
                    "total_equity": round(tot_eq, 2), "fleet_trend": fleet_trend,
                    "fleet_state": fleet_state,
                    "fleet_strategy": fleet_strategy,
                    "fleet_strategy_key": fleet_strategy_key,
                    "running": n_run, "count": len(rows)})


# -- fan-out actions ---------------------------------------------------------
_ACTIONS = {
    "start": ("/api/start", "POST"),
    "stop": ("/api/stop", "POST"),
    "close": ("/api/close", "POST"),
    "pause_on": ("/api/pause/on", "POST"),
    "pause_off": ("/api/pause/off", "POST"),
    "buy": ("/api/order/buy", "POST"),
    "sell": ("/api/order/sell", "POST"),
    "trend_auto": ("/api/trend/auto", "POST"),
    "trend_buy": ("/api/trend/buy", "POST"),
    "trend_sell": ("/api/trend/sell", "POST"),
    "range_clear": ("/api/range/clear", "POST"),
}


@app.route("/api/fleet/<action>", methods=["POST"])
def fleet_action(action):
    data = None            # JSON body forwarded to each instance (config action only)
    if action == "range":
        lo = request.values.get("low", "")
        hi = request.values.get("high", "")
        if lo == "" or hi == "":
            return jsonify({"ok": False, "msg": "need low and high"})
        path = f"/api/range?low={lo}&high={hi}"
        method = "POST"
    elif action == "basket_stop":
        val = request.values.get("value", "")
        mode = request.values.get("mode", "")
        path = (f"/api/basket_stop?mode={urllib.parse.quote(mode)}"
                f"&value={urllib.parse.quote(val)}")
        method = "POST"
    elif action == "strategy":
        val = request.values.get("value", "")
        if not val:
            return jsonify({"ok": False, "msg": "need a strategy"})
        path = f"/api/strategy?value={urllib.parse.quote(val)}"
        method = "POST"
    elif action == "config":
        # Push a set of Config-tab settings to EVERY instance (forwarded as JSON to
        # each one's /api/config). Blank fields are dropped so they are left unchanged.
        payload = request.get_json(silent=True) or {}
        data = {k: v for k, v in payload.items() if v not in (None, "")}
        if not data:
            return jsonify({"ok": False, "msg": "no settings to apply"})
        path = "/api/config"
        method = "POST"
    else:
        spec = _ACTIONS.get(action)
        if spec is None:
            return jsonify({"ok": False, "msg": f"unknown action {action!r}"})
        path, method = spec

    insts = _instances()
    # strategy/symbol/timeframe changes restart the engine -> allow more time
    to = 40 if action in ("strategy", "config") else 8

    def one(it):
        r = _call(it["port"], path, method=method, timeout=to, data=data)
        return it["name"], ("ok" if "_error" not in r and r.get("ok", True)
                            else (r.get("_error") or r.get("msg") or "failed"))

    results = dict(ThreadPoolExecutor(max_workers=8).map(one, insts)) if insts else {}
    return jsonify({"ok": True, "action": action, "results": results})


# ── auto-deploy control (served HERE so the supervisor needs no extra port) ──
_DATA_DIR     = os.path.join(HERE, "data")
_DEPLOY_CFG   = os.path.join(_DATA_DIR, "deploy_config.json")
_DEPLOY_STATE = os.path.join(_DATA_DIR, "deploy_state.json")
_DEPLOY_FAIL  = os.path.join(_DATA_DIR, "deploy_failed.json")
_DEPLOY_LOG   = os.path.join(HERE, "deploy", "deploy.log")
_DEPLOY_TRIG  = os.path.join(_DATA_DIR, "deploy_trigger")
_DEPLOY_DEFAULTS = {"auto_deploy_enabled": True, "auto_resume": True,
                    "poll_seconds": 60, "branch": "main"}


def _deploy_cfg():
    cfg = dict(_DEPLOY_DEFAULTS)
    try:
        if os.path.exists(_DEPLOY_CFG):
            with open(_DEPLOY_CFG, encoding="utf-8") as f:
                cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def _readjson(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _deploy_tail(n=50):
    # read only the last chunk of the (possibly large) log, not the whole file
    try:
        with open(_DEPLOY_LOG, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 65536))
            data = f.read().decode("utf-8", "replace")
        return "\n".join(data.splitlines()[-n:])
    except Exception:
        return "(no deploy log yet — is the supervisor running?)"


@app.route("/api/deploy/state")
def deploy_state():
    snap = _readjson(_DEPLOY_STATE)
    fail = _readjson(_DEPLOY_FAIL)
    return jsonify({"cfg": _deploy_cfg(),
                    "instances": snap.get("instances", {}),
                    "captured": snap.get("captured", ""),
                    "failed": fail or None,
                    "log": _deploy_tail(50)})


@app.route("/api/deploy/toggle", methods=["POST"])
def deploy_toggle():
    body = request.get_json(force=True, silent=True) or {}
    key, val = body.get("key"), body.get("value")
    if key not in ("auto_deploy_enabled", "auto_resume", "poll_seconds"):
        return jsonify({"ok": False, "msg": "unknown key"}), 400
    if key == "poll_seconds":
        try:
            val = max(15, int(val))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "msg": "poll_seconds must be a number"}), 400
    else:                                       # auto_deploy_enabled / auto_resume
        val = bool(val)
    cfg = _deploy_cfg()
    cfg[key] = val
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        with open(_DEPLOY_CFG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)}), 500
    return jsonify({"ok": True, "cfg": cfg})


@app.route("/api/deploy/now", methods=["POST"])
def deploy_now():
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        with open(_DEPLOY_TRIG, "w", encoding="utf-8") as f:
            f.write("now")
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)}), 500
    return jsonify({"ok": True})


PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1">
<title>Fleet Overview</title>
<style>
  :root { --bg:#0e1116; --panel:#171b22; --line:#262c36; --txt:#e6e9ef;
          --muted:#8b93a1; --green:#3fb950; --red:#f85149; --blue:#58a6ff;
          --amber:#d29922; }
  body { margin:0; background:var(--bg); color:var(--txt);
         font-family:ui-monospace,Menlo,Consolas,monospace; font-size:13px; }
  .wrap { max-width:1200px; margin:0 auto; padding:16px; }
  h1 { font-size:16px; letter-spacing:.08em; color:var(--muted); font-weight:600;
       text-transform:uppercase; margin:0 0 12px; }
  .panel { background:var(--panel); border:1px solid var(--line); border-radius:10px;
           padding:14px 16px; margin-bottom:14px; }
  .totrow { display:flex; gap:28px; flex-wrap:wrap; align-items:baseline; }
  .tot { font-size:26px; font-weight:700; }
  .lbl { color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:.06em; }
  table { width:100%; border-collapse:collapse; }
  th,td { text-align:left; padding:8px 10px; border-bottom:1px solid var(--line); white-space:nowrap; }
  th { color:var(--muted); font-size:10px; text-transform:uppercase; letter-spacing:.05em; }
  .g{color:var(--green)} .r{color:var(--red)} .b{color:var(--blue)} .a{color:var(--amber)} .m{color:var(--muted)}
  .pill{ padding:1px 8px; border-radius:10px; font-size:10px; font-weight:700; border:1px solid; }
  .btnrow{ display:flex; gap:8px; flex-wrap:wrap; margin-top:6px; }
  button{ background:transparent; color:var(--txt); border:1px solid var(--line);
          border-radius:8px; padding:9px 14px; font-family:inherit; font-size:12px;
          font-weight:600; cursor:pointer; }
  button:hover{ border-color:var(--muted); }
  .big{ padding:12px 18px; font-size:13px; }
  #startall{ border-color:var(--green); color:var(--green); }
  #killall{ border-color:var(--red); color:#fff; background:#5c1a1a; }
  input:not([type=radio]),select{ background:#0e1116; color:var(--txt); border:1px solid var(--line);
         border-radius:6px; padding:8px; width:90px; font-family:inherit; }
  select{ width:auto; }
  .bsopt{ display:inline-flex; align-items:center; gap:5px; cursor:pointer;
          padding:4px 10px; border:1px solid var(--line); border-radius:8px; }
  .bsopt:hover{ border-color:var(--muted); }
  .bsopt input[type=radio]{ width:auto; margin:0; accent-color:var(--blue); }
  .sub{ color:var(--muted); font-size:11px; margin:2px 0 8px; }
</style></head><body><div class=wrap>
  <h1>XAU Bot — Fleet Overview</h1>

  <div style="display:flex; gap:14px; margin-bottom:14px; flex-wrap:wrap">
    <div class="panel" style="flex:1; min-width:220px; text-align:center; padding:20px; margin:0">
      <div class="lbl">Fleet status</div>
      <div id="fleetstate" style="font-size:42px; font-weight:800; letter-spacing:.05em; margin-top:4px">—</div>
    </div>
    <div class="panel" style="flex:1; min-width:220px; text-align:center; padding:20px; margin:0">
      <div class="lbl">Current trend</div>
      <div id="fleettrend" style="font-size:42px; font-weight:800; letter-spacing:.05em; margin-top:4px">—</div>
    </div>
  </div>

  <div class="panel">
    <div class="totrow">
      <div><div class="lbl">Total net P&amp;L</div><div class="tot" id="totnet">—</div></div>
      <div><div class="lbl">Open basket P&amp;L</div><div class="tot" id="totpnl">—</div></div>
      <div><div class="lbl">Total equity</div><div class="tot" id="toteq">—</div></div>
      <div><div class="lbl">Running</div><div class="tot" id="totrun">—</div></div>
    </div>
  </div>

  <div class="panel">
    <div class="lbl">Master controls — apply to ALL instances</div>
    <div class="btnrow">
      <button id="startall" class="big" onclick="fleet('start','Start ALL instances?')">▶ START ALL</button>
      <button id="killall" class="big" onclick="fleet('stop','KILL ALL — stop every instance and CLOSE ALL trades?')">■ KILL ALL (stop &amp; close)</button>
      <button id="pauseall" class="big" onclick="fleet('pause_on','Pause ALL (no new orders)?')">⏸ PAUSE ALL</button>
      <button id="resumeall" class="big" style="border-color:var(--green);color:var(--green)" onclick="fleet('pause_off','Resume ALL?')">▶ RESUME ALL</button>
    </div>
    <div class="btnrow" style="margin-top:12px; align-items:center">
      <span class="m">Strategy (all):</span>
      <select id="stratsel" style="min-width:230px"></select>
      <button onclick="applyStrategyAll()">Apply to ALL (restarts)</button>
      <span id="stratcur" class="m" style="margin-left:6px"></span>
    </div>
    <div class="btnrow" style="margin-top:12px; align-items:center; flex-wrap:wrap">
      <span class="m">Config (all):</span>
      <label class="m">Symbol <input id="f_SYMBOL" type="text" placeholder="keep" style="width:100px"></label>
      <label class="m">TF <select id="f_TIMEFRAME"><option value="">keep</option><option>M1</option><option>M5</option><option>M15</option></select></label>
      <label class="m">Lot <input id="f_LOT" type="number" step="0.01" min="0.01" placeholder="keep" style="width:72px"></label>
      <label class="m">Trailing <select id="f_BASKET_TRAIL_ENABLED" onchange="fleetToggleTrail()"><option value="">keep</option><option value="true">ON</option><option value="false">OFF</option></select></label>
      <span id="f_trail" style="display:none">
        <label class="m">Arm <input id="f_BASKET_TRAIL_ARM" type="number" step="0.1" placeholder="keep" style="width:64px"></label>
        <label class="m">Give-back <input id="f_BASKET_TRAIL_GIVEBACK" type="number" step="0.1" placeholder="keep" style="width:64px"></label>
        <label class="m">Floor <input id="f_BASKET_TRAIL_FLOOR" type="number" step="0.1" placeholder="keep" style="width:64px"></label>
      </span>
      <label class="m">Daily target $ <input id="f_DAILY_PROFIT_TARGET" type="number" step="1" min="0" placeholder="keep" style="width:70px"></label>
      <label class="m">Daily loss $ <input id="f_DAILY_LOSS_LIMIT" type="number" step="1" max="0" placeholder="keep" style="width:70px"></label>
      <button onclick="applyConfigAll()">Apply to ALL</button>
    </div>
    <div class="sub" style="margin-top:4px">Blank = leave unchanged. Symbol/Timeframe restart each engine. Override per-instance from its own dashboard. (Basket stop is below.)</div>
    <div class="sub" style="margin-top:12px">Manual — all instances</div>
    <div class="btnrow">
      <button onclick="fleet('trend_auto')">TREND: AUTO</button>
      <button class="g" onclick="fleet('trend_buy')">TREND: BUY</button>
      <button class="r" onclick="fleet('trend_sell')">TREND: SELL</button>
      <button class="g" onclick="fleet('buy','Open a BUY on EVERY instance now?')">▲ BUY ALL</button>
      <button class="r" onclick="fleet('sell','Open a SELL on EVERY instance now?')">▼ SELL ALL</button>
      <button class="a" onclick="fleet('close','Close the basket on EVERY instance now?')">✕ CLOSE BASKET ALL</button>
    </div>
    <div class="btnrow" style="margin-top:8px; align-items:center">
      <span class="m">Price range (all):</span>
      <input id="rlow" placeholder="low">
      <input id="rhigh" placeholder="high">
      <button onclick="applyRangeAll()">Apply</button>
      <button onclick="fleet('range_clear')">Clear (auto)</button>
    </div>
    <div class="btnrow" style="margin-top:8px; align-items:center">
      <span class="m">Basket stop (all):</span>
      <label class="bsopt"><input type="radio" name="bsmode" value="hard" onchange="bsModeAll()"> $ Hard stop</label>
      <label class="bsopt"><input type="radio" name="bsmode" value="price" onchange="bsModeAll()"> ◎ Price stop</label>
      <span id="bsfleet" class="m" style="margin-left:6px"></span>
    </div>
    <div class="btnrow" id="bsopts" style="margin-top:6px; align-items:center"></div>
    <div class="sub" id="actnote"></div>
  </div>

  <div class="panel">
    <table>
      <thead><tr>
        <th>Instance</th><th>Account</th><th>Symbol</th><th>Strategy</th>
        <th>State</th><th>Open</th><th>Side</th><th>Net P&amp;L</th><th title="realized since the PKT reset vs the daily target">Daily P&amp;L</th><th>Basket P&amp;L</th>
        <th>Stop $</th><th>Equity</th><th>Last action</th>
      </tr></thead>
      <tbody id="rows"><tr><td colspan=13 class=m>loading…</td></tr></tbody>
    </table>
  </div>
  <div id="deploy" style="margin-top:18px;border:1px solid #262c36;border-radius:10px;padding:14px 16px;background:#141922">
    <div style="display:flex;align-items:center;gap:10px;margin-bottom:10px">
      <b>⟳ Auto-Deploy</b><span id="dpstatus" style="font-size:12px;color:#8b93a1"></span>
      <span style="flex:1"></span>
      <span id="dpfail" style="color:#f85149;font-size:12px"></span>
      <button onclick="dGo()" style="background:#1f6feb;border:1px solid #1f6feb;color:#fff;border-radius:7px;padding:6px 12px;cursor:pointer;font:inherit">Deploy now</button>
    </div>
    <div style="display:flex;gap:22px;flex-wrap:wrap;align-items:center;font-size:13px;color:#8b93a1">
      <label>auto-deploy <button id="dp_ad" onclick="dTg('auto_deploy_enabled')">…</button></label>
      <label>auto-resume <button id="dp_ar" onclick="dTg('auto_resume')">…</button></label>
      <label>poll <input id="dp_ps" type="number" min="15" step="5" style="width:68px;background:#0b0e13;color:#e6e9ef;border:1px solid #30363d;border-radius:6px;padding:4px" onchange="dPoll()"> s</label>
    </div>
    <pre id="dplog" style="margin-top:10px;background:#0b0e13;border:1px solid #262c36;border-radius:8px;padding:10px;max-height:200px;overflow:auto;white-space:pre-wrap;font-size:12px">…</pre>
  </div>
</div>
<script>
function money(x){ if(x===null||x===undefined) return '—';
  const n=Number(x); const c=n>=0?'g':'r'; return '<span class="'+c+'">'+(n>=0?'+':'')+n.toFixed(2)+'</span>'; }
function esc(x){ return (x==null?'':String(x)).replace(/&/g,'&amp;').replace(/</g,'&lt;'); }
function bsLabel(r){   // short text status of one instance's basket stop
  const m=r.basket_stop_mode||'default';
  if(m==='off') return 'OFF';
  if(m==='price') return '@'+(r.basket_stop_price!=null?Number(r.basket_stop_price).toFixed(0):'?')+' (price)';
  const v = r.basket_stop!=null ? '$'+Number(r.basket_stop).toFixed(0) : 'config';
  return (m==='dollar') ? v+' (custom)' : v+' (def)';
}
function stopCell(r){  // table cell version, colour-coded
  const m=r.basket_stop_mode||'default';
  if(m==='off') return '<span class=r title="no safety stop — blow-up risk">OFF ⚠</span>';
  if(m==='price') return '<span class=b title="price-level stop">@'+(r.basket_stop_price!=null?Number(r.basket_stop_price).toFixed(0):'?')+'</span>';
  const v = r.basket_stop!=null ? '$'+Number(r.basket_stop).toFixed(0) : '—';
  if(m==='dollar') return '<span class=a>'+v+' <span style="font-size:9px">custom</span></span>';
  return v+' <span class=m style="font-size:9px">def</span>';
}
async function refresh(){
  let d; try{ d=await (await fetch('/api/fleet/status')).json(); }catch(e){ return; }
  // Prominent fleet STATUS banner: RUNNING green, PAUSED amber, STOPPED muted.
  const sb = document.getElementById('fleetstate');
  const fs = d.fleet_state;
  if(fs==='RUNNING'){ sb.textContent='● RUNNING'; sb.style.color='var(--green)'; }
  else if(fs==='PAUSED'){ sb.textContent='⏸ PAUSED'; sb.style.color='var(--amber)'; }
  else if(fs==='STOPPED'){ sb.textContent='■ STOPPED'; sb.style.color='var(--muted)'; }
  else if(fs==='MIXED'){ sb.textContent='◪ MIXED'; sb.style.color='var(--blue)'; }
  else { sb.textContent='— offline'; sb.style.color='var(--muted)'; }
  // Show only the relevant pause/resume button for the current state.
  const pauseBtn = document.getElementById('pauseall');
  const resumeBtn = document.getElementById('resumeall');
  if(fs==='RUNNING'){ pauseBtn.style.display=''; resumeBtn.style.display='none'; }
  else if(fs==='PAUSED'){ pauseBtn.style.display='none'; resumeBtn.style.display=''; }
  else if(fs==='MIXED'){ pauseBtn.style.display=''; resumeBtn.style.display=''; }
  else { pauseBtn.style.display='none'; resumeBtn.style.display='none'; }  // STOPPED/offline
  // Show START only when stopped, KILL only when running/paused (both if mixed).
  const startBtn = document.getElementById('startall');
  const killBtn = document.getElementById('killall');
  if(fs==='STOPPED'){ startBtn.style.display=''; killBtn.style.display='none'; }
  else if(fs==='RUNNING' || fs==='PAUSED'){ startBtn.style.display='none'; killBtn.style.display=''; }
  else { startBtn.style.display=''; killBtn.style.display=''; }  // MIXED / offline -> both
  // Prominent fleet trend banner: BUY green, SELL red, else muted.
  const tb = document.getElementById('fleettrend');
  const ft = d.fleet_trend;
  if(ft==='BUY'){ tb.textContent='▲ BUY'; tb.style.color='var(--green)'; }
  else if(ft==='SELL'){ tb.textContent='▼ SELL'; tb.style.color='var(--red)'; }
  else if(ft==='MIXED'){ tb.textContent='MIXED'; tb.style.color='var(--amber)'; }
  else { tb.textContent='— (none running)'; tb.style.color='var(--muted)'; }
  // Current live strategy across the fleet + keep the picker in sync (unless the
  // user is actively choosing).
  const sc = document.getElementById('stratcur');
  if(d.fleet_strategy==='MIXED'){ sc.innerHTML = '<span class="a">live: MIXED — instances differ</span>'; }
  else if(d.fleet_strategy){ sc.innerHTML = 'live: <b class="b">'+esc(d.fleet_strategy)+'</b>'; }
  else { sc.textContent = 'live: — (none running)'; }
  const ssel = document.getElementById('stratsel');
  if(d.fleet_strategy_key && d.fleet_strategy_key!=='MIXED' && document.activeElement!==ssel && ssel.options.length){
    ssel.value = d.fleet_strategy_key;
  }
  document.getElementById('totnet').innerHTML = money(d.total_net);
  document.getElementById('totpnl').innerHTML = money(d.total_pnl);
  document.getElementById('toteq').textContent = (d.total_equity||0).toFixed(2);
  document.getElementById('totrun').textContent = d.running + ' / ' + d.count;
  const rows = d.instances.map(r=>{
    const iurl = location.protocol+'//'+location.hostname+':'+r.port+'/';
    const iname = '<a href="'+iurl+'" target="_blank" rel="noopener" title="Open '+esc(r.name)+' dashboard (:'+r.port+')" style="color:inherit;text-decoration:none">';
    if(!r.online) return '<tr><td>'+iname+'<b>'+esc(r.name)+'</b> <span class=m>↗</span></a></td><td colspan=12 class=r>offline — '+esc(r.error||'no response')+'</td></tr>';
    let state = r.running ? (r.paused ? '<span class="pill a" style="border-color:var(--amber)">PAUSED</span>'
                                      : '<span class="pill g" style="border-color:var(--green)">RUNNING</span>')
                          : '<span class="pill m" style="border-color:var(--muted)">STOPPED</span>';
    const dem = r.is_demo===false ? ' <span class=r>REAL</span>' : ' <span class=m>demo</span>';
    const side = r.basket_direction ? (r.basket_direction==='BUY'?'<span class=g>BUY</span>':'<span class=r>SELL</span>') : '—';
    const ov = r.trend_override ? ' <span class=a>('+esc(r.trend_override)+')</span>' : '';
    return '<tr>'
      + '<td>'+iname+'<b>'+esc(r.name)+'</b> <span class=m>:'+r.port+'</span> <span class=m style="font-size:10px">↗</span></a></td>'
      + '<td>'+(r.account?('#'+r.account):'—')+dem+'</td>'
      + '<td>'+esc(r.symbol||'—')+'</td>'
      + '<td class=m>'+esc(r.strategy||'—')+'</td>'
      + '<td>'+state+ov+'</td>'
      + '<td>'+(r.basket_count??'—')+'</td>'
      + '<td>'+side+'</td>'
      + '<td><b>'+money(r.net_pnl)+'</b></td>'
      + '<td>'+(function(){
          var tgt=Number(r.daily_target||0), lim=Number(r.daily_loss_limit||0);
          if(tgt<=0 && lim>=0) return '<span class=m>off</span>';
          if(r.daily_realized==null) return '<span class=m>—</span>';
          var rv=Number(r.daily_realized);
          var t=money(rv)+(tgt>0?(' <span class=m>/ $'+tgt.toFixed(0)+'</span>'):'');
          return r.daily_done ? '<b class=g>'+t+' ✓ DONE</b>' : '<b '+(rv<0?'class=r':'')+'>'+t+'</b>';
        })()+'</td>'
      + '<td>'+money(r.basket_pnl)+'</td>'
      + '<td>'+stopCell(r)+'</td>'
      + '<td>'+(r.equity!=null?Number(r.equity).toFixed(2):'—')+'</td>'
      + '<td class=m>'+esc(r.last_action||'')+'</td>'
      + '</tr>';
  });
  document.getElementById('rows').innerHTML = rows.join('') || '<tr><td colspan=13 class=m>no instances in instances.json</td></tr>';
  // Fleet basket-stop summary: one line if all instances agree, else per-instance.
  const onl = d.instances.filter(r=>r.online);
  const bsf = document.getElementById('bsfleet');
  if(!onl.length){ bsf.textContent=''; }
  else {
    const labels = onl.map(bsLabel);
    const allSame = labels.every(l=>l===labels[0]);
    const anyOff = onl.some(r=>r.basket_stop_off);
    if(allSame){
      bsf.innerHTML = 'current (all): <b '+(anyOff?'class=r':'')+'>'+esc(labels[0])+'</b>'+(anyOff?' ⚠ no stop':'');
    } else {
      bsf.innerHTML = 'current: '+onl.map(r=>esc(r.name)+' '+(r.basket_stop_off?'<span class=r>'+esc(bsLabel(r))+'</span>':'<b>'+esc(bsLabel(r))+'</b>')).join(' · ');
    }
  }
  // Pre-check the radio for the CURRENTLY-APPLIED fleet category (hard covers
  // default/dollar/off; price is its own), until the user picks one.
  const modes = [...new Set(onl.map(r=>r.basket_stop_mode||'default'))];
  const fleetMode = modes.length===1 ? modes[0] : null;
  const fleetRadio = fleetMode ? (fleetMode==='price' ? 'price' : 'hard') : null;
  if(!bsTouchedAll && fleetRadio && fleetRadio!==curBsMode){
    const rb=document.querySelector('input[name=bsmode][value="'+fleetRadio+'"]');
    if(rb){ rb.checked=true; curBsMode=fleetRadio; renderBsOpts(fleetRadio); }
  }
  if(curBsMode===null){                 // first load / mixed: default to Hard stop
    const m = fleetRadio || 'hard';
    const rb=document.querySelector('input[name=bsmode][value="'+m+'"]'); if(rb) rb.checked=true;
    curBsMode=m; renderBsOpts(m);
  }
}
async function fleet(action, confirmMsg){
  if(confirmMsg && !confirm(confirmMsg)) return;
  const r = await (await fetch('/api/fleet/'+action,{method:'POST'})).json();
  note(action, r.results);
  refresh();
}
async function applyRangeAll(){
  const lo=document.getElementById('rlow').value, hi=document.getElementById('rhigh').value;
  if(lo===''||hi===''){ alert('Enter both low and high.'); return; }
  const r = await (await fetch('/api/fleet/range?low='+encodeURIComponent(lo)+'&high='+encodeURIComponent(hi),{method:'POST'})).json();
  note('range', r.results); refresh();
}
let bsTouchedAll=false, curBsMode=null;
function bsSelectedMode(){ const r=document.querySelector('input[name=bsmode]:checked'); return r?r.value:'hard'; }
function bsModeAll(){ bsTouchedAll=true; curBsMode=bsSelectedMode(); renderBsOpts(curBsMode); }
function renderBsOpts(mode){        // mode = 'hard' | 'price'
  const el=document.getElementById('bsopts');
  if(mode==='price'){
    el.innerHTML='<input id="bsprice" type="number" step="0.01" placeholder="price e.g. 4100" style="width:150px"> <span class="m">price level (BUY→below, SELL→above) →</span> <button onclick="applyBsAll(\\'price\\')">Apply to ALL</button>';
  } else {
    el.innerHTML='<input id="bsval" type="number" step="1" placeholder="$ e.g. -40" style="width:120px"> <span class="m">$ floating loss →</span> <button onclick="applyBsAll(\\'dollar\\')">Apply to ALL</button> <button onclick="applyBsAll(\\'default\\')">Default</button> <button style="border-color:var(--red);color:var(--red)" onclick="applyBsAll(\\'off\\')">✕ Remove (off)</button>';
  }
}
async function applyBsAll(mode){    // mode = dollar | price | default | off
  let value='';
  if(mode==='dollar'){ value=(document.getElementById('bsval')||{}).value||'';
    if(value===''){ alert('Enter a $ loss, e.g. -40'); return; } }
  else if(mode==='price'){ value=(document.getElementById('bsprice')||{}).value||'';
    if(value===''){ alert('Enter a price level, e.g. 4100'); return; } }
  else if(mode==='off'){ if(!confirm('Remove the basket stop on EVERY instance? With NO stop a single runaway basket can wipe an account. Demo only — proceed?')) return; }
  const r = await (await fetch('/api/fleet/basket_stop?mode='+encodeURIComponent(mode)+'&value='+encodeURIComponent(String(value)),{method:'POST'})).json();
  note('basket_stop', r.results); refresh();
}
async function loadStrats(){
  try{
    const d = await (await fetch('/api/strategies')).json();
    const sel = document.getElementById('stratsel');
    sel.innerHTML = (d.strategies||[]).map(s=>'<option value="'+esc(s.key)+'">'+esc(s.name)+'</option>').join('');
  }catch(e){}
}
async function applyStrategyAll(){
  const sel = document.getElementById('stratsel');
  const key = sel.value, name = (sel.options[sel.selectedIndex]||{}).text || key;
  if(!key){ alert('Pick a strategy first.'); return; }
  if(!confirm('Switch EVERY instance to "'+name+'"?\\n\\nThis RESTARTS each engine and CLOSES any open basket. Running instances restart with the new strategy; stopped ones will use it on next start.')) return;
  document.getElementById('actnote').textContent = 'strategy → applying "'+name+'" (restarting engines, may take a few seconds)…';
  const r = await (await fetch('/api/fleet/strategy?value='+encodeURIComponent(key),{method:'POST'})).json();
  note('strategy', r.results); refresh();
}
function fleetToggleTrail(){
  const on=document.getElementById('f_BASKET_TRAIL_ENABLED').value==='true';
  document.getElementById('f_trail').style.display = on ? '' : 'none';
}
async function applyConfigAll(){
  const g=id=>(document.getElementById(id).value||'').trim();
  const body={};
  if(g('f_SYMBOL')) body.SYMBOL=g('f_SYMBOL');
  if(g('f_TIMEFRAME')) body.TIMEFRAME=g('f_TIMEFRAME');
  if(g('f_LOT')) body.LOT=g('f_LOT');
  if(g('f_DAILY_PROFIT_TARGET')!=='') body.DAILY_PROFIT_TARGET=g('f_DAILY_PROFIT_TARGET');
  if(g('f_DAILY_LOSS_LIMIT')!=='') body.DAILY_LOSS_LIMIT=g('f_DAILY_LOSS_LIMIT');
  const te=g('f_BASKET_TRAIL_ENABLED');
  if(te!==''){
    body.BASKET_TRAIL_ENABLED=(te==='true');
    if(te==='true'){
      if(g('f_BASKET_TRAIL_ARM')) body.BASKET_TRAIL_ARM=g('f_BASKET_TRAIL_ARM');
      if(g('f_BASKET_TRAIL_GIVEBACK')) body.BASKET_TRAIL_GIVEBACK=g('f_BASKET_TRAIL_GIVEBACK');
      if(g('f_BASKET_TRAIL_FLOOR')) body.BASKET_TRAIL_FLOOR=g('f_BASKET_TRAIL_FLOOR');
    }
  }
  if(Object.keys(body).length===0){ alert('Fill at least one field (blank = unchanged).'); return; }
  const restarts = ('SYMBOL' in body)||('TIMEFRAME' in body);
  if(!confirm('Apply these settings to ALL instances?'+(restarts?'\\n\\nSymbol/Timeframe RESTART each engine and close open baskets.':''))) return;
  document.getElementById('actnote').textContent='config → applying…';
  let r; try{ r=await (await fetch('/api/fleet/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})).json(); }
  catch(e){ document.getElementById('actnote').textContent='config → failed'; return; }
  if(!r.ok){ document.getElementById('actnote').textContent='config → '+(r.msg||'failed'); return; }
  note('config', r.results); refresh();
}
function note(action, results){
  const parts = Object.entries(results||{}).map(([k,v])=>k+': '+v);
  document.getElementById('actnote').textContent = action+' → '+(parts.join('   ')||'no instances');
}
function dBtn(id,on){var x=document.getElementById(id);if(!x)return;x.textContent=on?'ON':'OFF';
  x.style.cssText='border:1px solid '+(on?'#2ea043':'#30363d')+';background:'+(on?'#17351f':'#21262d')+
  ';color:'+(on?'#3fb950':'#e6e9ef')+';border-radius:7px;padding:4px 12px;cursor:pointer;font:inherit';}
async function dLoad(){
  let d; try{ d=await (await fetch('/api/deploy/state')).json(); }catch(e){ return; }
  const c=d.cfg||{};
  dBtn('dp_ad',c.auto_deploy_enabled); dBtn('dp_ar',c.auto_resume);
  const ps=document.getElementById('dp_ps'); if(ps && document.activeElement!==ps) ps.value=c.poll_seconds;
  const insts=d.instances||{}; const n=Object.keys(insts).length;
  const run=Object.values(insts).filter(v=>v.running===true).length;
  document.getElementById('dpstatus').textContent=
    (c.branch||'main')+' · '+run+'/'+n+' running'+(d.captured?' · snapshot '+d.captured.replace('T',' '):'');
  document.getElementById('dpfail').textContent=
    d.failed?('⚠ deploy of '+String(d.failed.bad||'').slice(0,7)+' failed & rolled back — push a fix'):'';
  document.getElementById('dplog').textContent=d.log||'';
}
async function dTg(k){ let d; try{ d=await (await fetch('/api/deploy/state')).json(); }catch(e){ return; }
  await fetch('/api/deploy/toggle',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({key:k,value:!d.cfg[k]})}); dLoad(); }
async function dPoll(){ const v=+document.getElementById('dp_ps').value||60;
  await fetch('/api/deploy/toggle',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({key:'poll_seconds',value:Math.max(15,v)})}); }
async function dGo(){ if(confirm('Pull latest and restart the fleet now?')){
  await fetch('/api/deploy/now',{method:'POST'});
  alert('Triggered — the supervisor will deploy on its next tick.'); } }
loadStrats();
// Self-scheduling pollers: fire again only AFTER the previous call finishes, so a
// slow /api/fleet/status (it fans out to every instance) can never pile up
// overlapping requests and swamp the browser's ~6-connection-per-host limit.
function poll(fn, gap){
  (async function loop(){
    try { await fn(); } catch(e){ /* ignore and keep looping */ }
    setTimeout(loop, gap);
  })();
}
poll(refresh, 2000);   // fleet status (fans out to all instances)
poll(dLoad, 4000);     // auto-deploy card
</script></body></html>"""


@app.route("/")
def index():
    return Response(PAGE, mimetype="text/html")


if __name__ == "__main__":
    host = getattr(config, "DASHBOARD_HOST", "127.0.0.1")
    port = int(getattr(config, "OVERVIEW_PORT", 4999))
    where = "127.0.0.1" if host in ("127.0.0.1", "localhost") else host
    print(f"Fleet overview at http://{where}:{port}  (Ctrl-C to quit)")
    app.run(host=host, port=port, debug=False, threaded=True)
