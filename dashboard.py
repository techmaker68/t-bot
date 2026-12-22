"""
dashboard.py — a simple local web UI for the bot.

Run:  python dashboard.py
Then open the printed address (http://127.0.0.1:5000) in your browser.

Shows: account + config, live price/trend, the open basket and its P&L, and a
scrolling log. Buttons: START the engine, and a big red KILL SWITCH that stops
it (and closes the basket if not in dry-run).

This UI is local-only (binds to 127.0.0.1) — it is not exposed to the internet.
"""

import os
import logging
import threading
from collections import deque

from datetime import date, timedelta
from flask import Flask, jsonify, render_template_string, request, Response

import config
import store
import strategies
from engine import TradingEngine

app = Flask(__name__)

# Silence Flask/werkzeug's per-request access log ("GET /api/status 200 -")
# so the terminal shows only the bot's own trading log. Errors (500s) still show.
logging.getLogger("werkzeug").setLevel(logging.ERROR)


@app.before_request
def _require_password():
    """Optional shared-password gate on EVERY route.

    Off when config.DASHBOARD_PASSWORD is blank (local/RDP use). When set — which
    you should do whenever the dashboard is bound to the network — the browser
    prompts for a login and any request without the right password is refused.
    """
    pw = (getattr(config, "DASHBOARD_PASSWORD", "") or "").strip()
    if not pw:
        return  # auth disabled
    auth = request.authorization
    if auth is None or (auth.password or "") != pw:
        return Response(
            "Authentication required.", 401,
            {"WWW-Authenticate": 'Basic realm="XAU Scalper Dashboard"'})

# Shared state between the web requests and the bot thread.
LOGS = deque(maxlen=400)          # recent log lines for the UI
_engine = None                    # current TradingEngine instance
_thread = None                    # thread running the engine loop
_lock = threading.Lock()

# Staged manual-control values set while the engine is STOPPED, applied to the engine
# when it next starts (so you can configure trend / price range / basket stop / kill /
# pause first, then press START). When the engine is running the controls act on it
# live AND update this so a restart keeps them. Order-now (buy/sell/close) is not here
# — those place live orders and need a running engine.
_pending = {}                     # keys: trend_override, range, basket_stop, kill_price, paused


def _apply_pending(eng):
    """Apply any staged manual-control values to a freshly-created engine (called on
    START, before the engine thread runs, so the first cycle already respects them)."""
    p = _pending
    try:
        if "trend_override" in p:
            eng.set_trend_override(p["trend_override"])
        if "range" in p:
            eng.set_price_range(p["range"][0], p["range"][1])
        if "basket_stop" in p:
            eng.set_basket_stop(p["basket_stop"]["mode"], p["basket_stop"].get("value"))
        if "kill_price" in p:
            eng.set_kill_price(p["kill_price"])
        if "paused" in p:
            eng.set_paused(bool(p["paused"]))
    except Exception as e:
        _log_sink(f"[UI] applying staged controls failed: {e!r}")


def _log_sink(line):
    LOGS.append(line)
    print(line, flush=True)       # also echo to the console running the server


def _is_running():
    return _thread is not None and _thread.is_alive()


PAGE = """
<!doctype html><html><head><meta charset="utf-8">
<title>XAU/USD Basket Scalper</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root { --bg:#0e1116; --panel:#171b22; --line:#262c36; --txt:#e6e9ef;
          --muted:#8b93a1; --green:#3fb950; --red:#f85149; --blue:#58a6ff;
          --amber:#d29922; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--txt);
         font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; }
  header { padding:14px 20px; border-bottom:1px solid var(--line);
           display:flex; align-items:center; gap:16px; flex-wrap:wrap; }
  h1 { font-size:16px; margin:0; }
  .pill { padding:2px 10px; border-radius:999px; font-size:12px;
          border:1px solid var(--line); }
  .on { color:var(--green); border-color:var(--green); }
  .off { color:var(--muted); }
  .wrap { display:grid; grid-template-columns:1fr 1fr; gap:16px; padding:16px;
          max-width:1100px; margin:0 auto; }
  @media (max-width:760px){ .wrap{ grid-template-columns:1fr; } }
  .panel { background:var(--panel); border:1px solid var(--line);
           border-radius:10px; padding:14px 16px; }
  .panel h2 { font-size:12px; text-transform:uppercase; letter-spacing:.06em;
              color:var(--muted); margin:0 0 10px; }
  .kv { display:flex; justify-content:space-between; padding:3px 0;
        border-bottom:1px dashed #21262d; }
  .kv:last-child{ border-bottom:0; }
  .kv b { color:var(--txt); font-weight:600; }
  .big { font-size:28px; font-weight:700; }
  .buttons { display:flex; gap:12px; padding:0 16px 16px; max-width:1100px;
             margin:0 auto; }
  button { flex:1; padding:14px; font-size:15px; font-weight:700; cursor:pointer;
           border-radius:10px; border:1px solid var(--line); color:var(--txt);
           background:#21262d; }
  button:disabled{ opacity:.4; cursor:not-allowed; }
  #start { border-color:var(--green); color:var(--green); }
  #kill  { border-color:var(--red);  color:#fff; background:#5c1a1a; }
  #log { background:#0a0d12; border:1px solid var(--line); border-radius:10px;
         margin:0 16px 20px; max-width:1100px; padding:12px; height:280px;
         overflow:auto; white-space:pre-wrap; font-size:12.5px; color:#c9d1d9; }
  .g{color:var(--green)} .r{color:var(--red)} .b{color:var(--blue)}
  .a{color:var(--amber)} .m{color:var(--muted)}
  .note{ max-width:1100px; margin:0 auto 12px; padding:0 16px; color:var(--muted);
         font-size:12px; }
  .full{ max-width:1100px; margin:0 auto; padding:0 16px 16px; }
  .perf{ display:grid; grid-template-columns:repeat(3,auto) 1fr; gap:22px;
         align-items:center; }
  @media (max-width:760px){ .perf{ grid-template-columns:1fr 1fr; } }
  .ring{ width:104px; height:104px; border-radius:50%; position:relative;
         background:conic-gradient(var(--c,#3fb950) calc(var(--pct,0)*3.6deg), #21262d 0); }
  .ring .hole{ position:absolute; inset:11px; border-radius:50%; background:var(--panel);
               display:grid; place-items:center; text-align:center; }
  .ring .hole b{ font-size:20px; } .ring .hole small{ color:var(--muted); font-size:10px;
               text-transform:uppercase; letter-spacing:.05em; }
  .ringwrap{ text-align:center; } .ringwrap span{ display:block; margin-top:6px;
             color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:.05em; }
  #chart{ width:100%; height:120px; }
  table{ width:100%; border-collapse:collapse; font-size:12.5px; }
  th,td{ text-align:right; padding:6px 10px; border-bottom:1px solid #21262d; }
  th:first-child,td:first-child,th:nth-child(2),td:nth-child(2){ text-align:left; }
  th{ color:var(--muted); text-transform:uppercase; font-size:10.5px; letter-spacing:.05em;
      position:sticky; top:0; background:var(--panel); }
  .tbl-scroll{ max-height:300px; overflow:auto; }
  .win{ color:var(--green); } .loss{ color:var(--red); }
  .empty{ color:var(--muted); padding:16px; text-align:center; }
  .hedgebadge{ display:inline-block; margin-left:5px; padding:0 5px; border-radius:4px;
    font-size:10px; font-weight:700; color:var(--amber); border:1px solid var(--amber); }
  .filters{ display:flex; gap:6px; align-items:center; flex-wrap:wrap; }
  .fbtn{ flex:none; padding:5px 12px; font-size:12px; font-weight:600;
         border-radius:7px; border:1px solid var(--line); background:#21262d;
         color:var(--muted); cursor:pointer; }
  .fbtn.active{ color:var(--txt); border-color:var(--blue); background:#1b2330; }
  #dayPick, #stratPick, #symPick{ padding:5px 8px; font-size:12px; border-radius:7px;
            cursor:pointer; border:1px solid var(--line); background:#21262d;
            color:var(--txt); font-family:inherit; }
  .mrow{ display:flex; gap:8px; align-items:center; flex-wrap:wrap; padding:6px 0;
         border-bottom:1px dashed #21262d; }
  .mrow:last-child{ border-bottom:0; }
  .mlabel{ width:92px; color:var(--muted); text-transform:uppercase;
           font-size:11px; letter-spacing:.05em; }
  .minp{ width:96px; padding:5px 8px; font-size:12px; border-radius:7px;
         border:1px solid var(--line); background:#21262d; color:var(--txt);
         font-family:inherit; }
  #manual.disabled{ opacity:.45; pointer-events:none; }
  .mrow.disabled{ opacity:.45; pointer-events:none; }
  .bsopt{ display:inline-flex; align-items:center; gap:5px; cursor:pointer;
          padding:4px 10px; border:1px solid var(--line); border-radius:7px;
          font-size:12px; font-weight:600; }
  .bsopt:hover{ border-color:var(--muted); }
  .bsopt input[type=radio]{ margin:0; accent-color:var(--blue); }
  .cfggrid{ display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr));
            gap:12px; }
  .cfggrid label{ display:flex; flex-direction:column; gap:4px; font-size:11px;
            text-transform:uppercase; letter-spacing:.04em; color:var(--muted); }
  .cfggrid input, .cfggrid select{ padding:7px 9px; font-size:13px; border-radius:7px;
            border:1px solid var(--line); background:#21262d; color:var(--txt);
            font-family:inherit; text-transform:none; letter-spacing:normal; }
  .cfggrid .rq{ color:var(--amber); font-size:9px; }
  .cfgdesc{ color:var(--muted); font-size:10.5px; text-transform:none;
            letter-spacing:normal; line-height:1.35; font-weight:400;
            display:-webkit-box; -webkit-box-orient:vertical; -webkit-line-clamp:2;
            overflow:hidden; }
  .cfgdesc.expanded{ -webkit-line-clamp:unset; overflow:visible; }
  .cfgmore{ display:inline-block; margin-top:2px; font-size:10px; color:var(--blue);
            cursor:pointer; text-transform:none; letter-spacing:normal; user-select:none;
            font-weight:600; }
  .cfgmore:hover{ text-decoration:underline; }
  #cfgStratDesc{ border:1px solid var(--line); background:#0d1117; border-radius:8px;
            padding:10px 12px; margin-bottom:14px; font-size:12.5px; line-height:1.5;
            color:var(--txt); }
  #cfgStratDesc b{ color:var(--blue); }
  #cfgpanel{ display:none; }
  #cfgpanel.open{ display:block; }
  #btpanel{ display:none; }
  #btpanel.open{ display:block; }
  .btstat{ display:grid; grid-template-columns:repeat(auto-fit,minmax(120px,1fr));
           gap:10px; margin-top:12px; }
  .btstat .cell{ background:#0d1117; border:1px solid var(--line); border-radius:8px;
           padding:10px 12px; }
  .btstat .cell b{ font-size:18px; display:block; }
  .btstat .cell small{ color:var(--muted); font-size:10px; text-transform:uppercase;
           letter-spacing:.05em; }
</style></head><body>
<header>
  <h1>XAU/USD Basket Scalper</h1>
  <span id="run" class="pill off">stopped</span>
  <span id="mode" class="pill"></span>
  <span id="acct" class="pill"></span>
  <span id="strat" class="pill" style="border-color:var(--blue);color:var(--blue)" title=""></span>
  <span id="cfgtoggle" class="pill" style="cursor:pointer;margin-left:auto" onclick="toggleConfig()">⚙ Config</span>
  <span id="bttoggle" class="pill" style="cursor:pointer" onclick="toggleBacktest()">📊 Backtest</span>
</header>

<div class="note" id="warn"></div>

<div class="wrap">
  <div class="panel">
    <h2>Live basket</h2>
    <div class="kv"><span>Combined P&L</span><b class="big" id="pnl">$0.00</b></div>
    <div class="kv"><span title="deepest this basket has floated against you (max adverse excursion)">Worst so far</span><b id="worst" class="m">$0.00</b></div>
    <div class="kv"><span>Open trades</span><b id="count">0</b></div>
    <div class="kv"><span>Basket side</span><b id="side">—</b></div>
    <div class="kv"><span title="Clock time the current basket's first leg opened, and how long ago.">Opened</span><b id="openedAt" class="m">—</b></div>
    <div class="kv"><span>Last action</span><b id="action" class="m">idle</b></div>
    <div class="kv" style="align-items:flex-start"><span title="Shared entry filters gating NEW entries for the running strategy right now. A blue chip is ON; a struck-through grey chip is configured but currently OFF (e.g. the ADX filter switch is off fleet-wide).">Active filters</span><b id="activeFilters" class="m" style="text-align:right">—</b></div>
    <div class="kv" id="regimerow" style="display:none"><span title="Regime Router: the detected market condition and the sub-strategy it handed this basket to">Regime → strategy</span><b id="rv_regime" class="m">—</b></div>
    <div class="kv"><span title="realized P&L since the PKT reset; at the target/limit the instance stops opening NEW baskets (an open one finishes) until the reset">Daily P&amp;L</span><b id="daily" class="m">—</b></div>
    <div id="recovbox" style="display:none;border-top:1px solid var(--line);margin-top:8px;padding-top:8px">
      <div style="color:var(--amber);font-weight:700;font-size:11px;letter-spacing:.05em;margin-bottom:5px">⚑ RECOVERY MODE — parked basket + live scalps</div>
      <div class="kv"><span>Parked (stuck)</span><b id="rv_parked">—</b></div>
      <div class="kv"><span>Recovery scalp</span><b id="rv_recov">—</b></div>
      <div class="kv"><span>Banked this episode</span><b id="rv_banked">—</b></div>
      <div style="margin-top:8px;display:flex;align-items:center;gap:8px">
        <button id="addrecov" onclick="addRecoveryLeg()"
          style="font-size:12px;padding:5px 11px;border:1px solid var(--line);border-radius:6px;background:transparent;color:var(--fg);cursor:pointer">
          + Add recovery burst</button>
        <span class="m" id="addrecov_hint" style="font-size:11px"></span>
      </div>
    </div>
  </div>
  <div class="panel">
    <h2>Market &amp; account</h2>
    <div class="kv"><span>Symbol</span><b id="symbol">—</b></div>
    <div class="kv"><span>Bid / Ask</span><b id="px">—</b></div>
    <div class="kv"><span>Spread</span><b id="spread">—</b></div>
    <div class="kv"><span>Trend filter</span><b id="trend">—</b></div>
    <div class="kv"><span>Equity</span><b id="equity">—</b></div>
  </div>
  <div class="panel">
    <h2>Targets</h2>
    <div class="kv"><span>Profit target</span><b id="tp">—</b></div>
    <div class="kv"><span>Basket stop</span><b id="sl">—</b></div>
    <div class="kv"><span>Grid step</span><b id="grid">—</b></div>
    <div class="kv"><span>Max trades</span><b id="max">—</b></div>
  </div>
  <div class="panel">
    <h2>Config</h2>
    <div class="kv"><span>Lot per trade</span><b id="lot">—</b></div>
    <div class="kv"><span>Trend MA</span><b id="ma">—</b></div>
    <div class="kv"><span>Timeframe</span><b id="tf">—</b></div>
    <div class="kv"><span>Loop</span><b id="loop">—</b></div>
  </div>
</div>

<div class="buttons">
  <button id="start" onclick="act('start')">▶ START</button>
  <button id="kill"  onclick="killIt()">■ KILL SWITCH (stop &amp; close all)</button>
</div>

<div class="full">
  <div class="panel" id="brkpanel">
    <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:10px">
      <h2 style="margin:0">Breakout Probability <span id="brkmeta" class="m" style="font-size:11px"></span></h2>
      <span class="m" style="font-size:11px">odds the NEXT candle tags each level, given the last candle's colour</span>
    </div>
    <div id="brkbody" class="m" style="font-size:12px">—</div>
  </div>
</div>

<div class="full">
  <div class="panel" id="manual">
    <h2>Manual controls <span id="mstate" style="color:var(--muted)">(start the engine to use)</span></h2>
    <div class="mrow">
      <span class="mlabel">Trend</span>
      <button class="fbtn" id="tr-auto" onclick="setTrend('auto')">AUTO</button>
      <button class="fbtn" id="tr-buy"  onclick="setTrend('buy')">BUY</button>
      <button class="fbtn" id="tr-sell" onclick="setTrend('sell')">SELL</button>
      <span id="trendcur" class="m" style="margin-left:6px"></span>
    </div>
    <div class="mrow">
      <span class="mlabel">Price range</span>
      <input class="minp" id="rlow"  type="number" step="0.01" placeholder="low">
      <input class="minp" id="rhigh" type="number" step="0.01" placeholder="high">
      <button class="fbtn" onclick="applyRange()">Apply</button>
      <button class="fbtn" onclick="clearRange()">Clear (auto)</button>
      <span id="rangecur" class="m" style="margin-left:6px"></span>
    </div>
    <div class="mrow" id="orderrow">
      <span class="mlabel">Order now</span>
      <button class="fbtn" id="mbuy"  style="border-color:var(--green);color:var(--green)" onclick="manualOrder('buy')">▲ BUY</button>
      <button class="fbtn" id="msell" style="border-color:var(--red);color:var(--red)" onclick="manualOrder('sell')">▼ SELL</button>
      <button class="fbtn" id="mclose" style="border-color:var(--amber);color:var(--amber)" onclick="closeBasket()">✕ CLOSE BASKET</button>
      <button class="fbtn" id="mpause" onclick="pauseToggle()">⏸ PAUSE</button>
      <span id="pausecur" class="m" style="margin-left:6px">manual orders ignore the price range</span>
    </div>
    <div class="mrow">
      <span class="mlabel">Basket stop</span>
      <label class="bsopt"><input type="radio" name="bsmode" value="hard" onchange="bsModeSel()"> $ Hard stop</label>
      <label class="bsopt"><input type="radio" name="bsmode" value="price" onchange="bsModeSel()"> ◎ Price stop</label>
      <span id="bscur" class="m" style="margin-left:6px"></span>
    </div>
    <div class="mrow" id="bsopts"></div>
    <div class="mrow">
      <span class="mlabel" title="When the market reaches this price the WHOLE bot stops, closes all trades and does not reopen">Kill @ price</span>
      <input class="minp" id="killpx" type="number" step="0.01" placeholder="price">
      <button class="fbtn" style="border-color:var(--red);color:var(--red)" onclick="armKill()">⚠ Arm kill</button>
      <button class="fbtn" onclick="clearKill()">Disarm</button>
      <span id="killcur" class="m" style="margin-left:6px"></span>
    </div>
  </div>
</div>

<div class="full">
  <div class="panel" id="cfgpanel">
    <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:12px">
      <h2 style="margin:0">Configuration</h2>
      <span class="m" style="font-size:11px">edit here instead of config.py — saved on the server, survives restarts</span>
    </div>
    <div id="cfgStratDesc">Select a strategy to see what it does.</div>
    <div class="cfggrid">
      <label>Strategy <span class="rq">restart</span><select id="cfg_STRATEGY" onchange="showStratDesc()"></select>
        <small class="cfgdesc">The trading logic that decides entries and exits. Its full description is shown in the box above.</small></label>
      <label>Symbol <span class="rq">restart</span><input id="cfg_SYMBOL" type="text">
        <small class="cfgdesc">Instrument to trade, e.g. XAUUSD (gold), BTCUSD, EURUSD. Change only while flat — a restart re-resolves it.</small></label>
      <label>Timeframe <span class="rq">restart</span><select id="cfg_TIMEFRAME" onchange="updateCfgHints()"><option>M1</option><option>M5</option><option>M15</option></select>
        <small class="cfgdesc">Candle size used for the trend filter. The trend MA is this many candles long (e.g. M5 × 12 = 1h).</small></label>
      <label>Lot size <input id="cfg_LOT" type="number" step="0.01" min="0.01">
        <small class="cfgdesc">Size of each individual order, in lots. 0.01 = the smallest (micro) size ≈ $1 per $1 gold move.</small></label>
      <label>Trailing profit <select id="cfg_BASKET_TRAIL_ENABLED" onchange="toggleTrail()"><option value="true">ON</option><option value="false">OFF</option></select>
        <small class="cfgdesc">Basket scalps: ON = a basket arms past its target and locks in profit on a give-back from the peak; OFF = it closes at the flat profit target.</small></label>
      <div id="trailfields" style="display:contents">
        <label>Trail arm ($) <input id="cfg_BASKET_TRAIL_ARM" type="number" step="0.1" min="0.1">
          <small class="cfgdesc">Profit ($) that ARMS the trail. Once armed, the basket rides and closes when profit gives back the amount below from its peak.</small></label>
        <label>Trail give-back ($) <input id="cfg_BASKET_TRAIL_GIVEBACK" type="number" step="0.1" min="0.1">
          <small class="cfgdesc">How much profit may fall from its peak (after arming) before the trail closes the basket.</small></label>
        <label>Trail floor ($) <input id="cfg_BASKET_TRAIL_FLOOR" type="number" step="0.1" min="0">
          <small class="cfgdesc">Pre-arm lock: if profit reaches this but not the arm, then fades back to it, close here. Keep (arm − give-back) ≥ floor so an armed basket never closes below it.</small></label>
      </div>
      <label>Daily profit target ($) <input id="cfg_DAILY_PROFIT_TARGET" type="number" step="1" min="0">
        <small class="cfgdesc">Stop opening NEW baskets once realized P&amp;L for the day reaches this (an open basket still finishes). Resets at 8am PKT. 0 = off.</small></label>
      <label>Daily loss limit ($) <input id="cfg_DAILY_LOSS_LIMIT" type="number" step="1" max="0">
        <small class="cfgdesc">Stop opening NEW baskets once realized P&amp;L for the day falls to this (NEGATIVE, e.g. -100). Resets at 8am PKT. 0 = off.</small></label>
      <label data-cfgstrat="grid_range_scalp_break_v2 grid_range_scalp_ma_v2">Range-scalp legs (burst) <input id="cfg_RANGE_BURST" type="number" step="1" min="1" max="12">
        <small class="cfgdesc">v2 Range Scalp only: how many 0.01 legs each basket stacks (and caps at). Fewer = smaller loss when the range breaks — with a $20 range, ~(range/2 × legs): 2 legs ≈ −$20, 6 ≈ −$60. Ignored by other strategies.</small></label>
      <label>Basket legs (per basket) <input id="cfg_BASKET_BURST" type="number" step="1" min="0" max="10">
        <small class="cfgdesc">Fixed number of 0.01 legs PER BASKET, for ALL strategies — the basket opens this many at once on entry and does <b>NOT</b> grow beyond it (no trickle-adds). <b>0 = each strategy's own default</b> (e.g. Grid Basket Scalp = 6; hybrids open 1 then trickle up to 6). Setting 1–10 pins a fixed basket size for whatever strategy is running (still capped at its max_trades). Applied live.</small></label>
      <label>Basket profit target ($) <input id="cfg_BASKET_PROFIT_TARGET" type="number" step="0.5" min="0">
        <small class="cfgdesc">Combined $ profit at which the WHOLE basket closes, for ALL strategies. <b>0 = each strategy's own default</b> (e.g. Grid Basket Scalp = $2). Any value &gt; 0 forces that target for whatever strategy is running. Applied live each cycle.</small></label>
      <label>Basket stop loss ($) <input id="cfg_BASKET_STOP_LOSS" type="number" step="0.5" max="0">
        <small class="cfgdesc">Combined $ loss (NEGATIVE, e.g. −8) at which the WHOLE basket closes, for ALL strategies — the loss-side twin of the target above. <b>0 = off</b> (the mode-based "Basket stop" control above governs). Any value &lt; 0 forces that hard $ stop for whatever strategy is running, <b>overriding the stop-control mode</b> (so it works even when that is set to off). Applied live each cycle.</small></label>
      <label data-cfgstrat="trend_rider">Trend Rider stop ($, negative) <input id="cfg_TREND_RIDER_STOP" type="number" step="0.5" max="-0.5">
        <small class="cfgdesc">Trend Rider only: the bounded floating-$ loss at which the single position is cut (NEGATIVE, e.g. −5). The winner is left uncapped (rides to the trend flip) — only the loss is capped here. −5 = default (−2 to −8 all backtest PF ≈ 1.1). Ignored by other strategies.</small></label>
      <label data-cfgstrat="grid_recent_range_scalp">Recent-range scalp legs (burst) <input id="cfg_RECENT_RANGE_BURST" type="number" step="1" min="1" max="12">
        <small class="cfgdesc">Recent-Range Scalp only: how many 0.01 legs each basket stacks (and caps at). 1 = single leg = best/safe (backtest PF ~0.98–1.00). MORE legs amplify the loss — a break closes all legs together (burst 6 hit a −$1022 basket). Ignored by other strategies.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — entry trigger <select id="cfg_ELDER_INTRABAR"><option value="false">CONFIRMED-CLOSE (wait for M5 close)</option><option value="true">INTRABAR (flip when live price crosses)</option></select>
        <small class="cfgdesc">Elder Ratchet only: CONFIRMED-CLOSE (default) = flip only when an M5 bar CLOSES through the trail (non-repainting). INTRABAR = flip the moment live price crosses the trail (earlier entry; the trail level is still a stable completed-bar value, so not a repaint). Runs on the ~1s loop. Backtest (per-tick) favoured intrabar (4/4 vs 3/4 quarters) but the live 1s loop may narrow it. Ignored by other strategies.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — trade days <select id="cfg_ELDER_THU_FRI_ONLY"><option value="false">ALL days</option><option value="true">Thu &amp; Fri only</option></select>
        <small class="cfgdesc">Elder Ratchet only: ALL days (default) or only OPEN on Thursday &amp; Friday (UTC). Ignored by other strategies.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — flip sensitivity k <input id="cfg_ELDER_K" type="number" step="0.1" min="0.1" max="10">
        <small class="cfgdesc">Elder Ratchet only: SafeZone trail distance = k × average adverse penetration. 3.0 = validated. Lower = tighter trail, flips more / whipsaws; higher = looser, flips less. Ignored by other strategies.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — penetration lookback (bars) <input id="cfg_ELDER_LEN" type="number" step="1" min="2" max="250">
        <small class="cfgdesc">Elder Ratchet only: bars over which the average adverse penetration is measured (Elder default 20). Ignored by other strategies.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — ratchet arm (×ATR) <input id="cfg_ELDER_ARM" type="number" step="0.5" min="0.1" max="20">
        <small class="cfgdesc">Elder Ratchet only: ride UNTRAILED until the trade is this × ATR14 in profit, THEN start locking. 3.0 = validated. Ignored by other strategies.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — ratchet give-back (×ATR) <input id="cfg_ELDER_GIVE" type="number" step="0.5" min="0.1" max="20">
        <small class="cfgdesc">Elder Ratchet only: once armed, lock a stop this × ATR14 behind the peak (ratchets). 1.5 = validated. (arm − give) = the minimum profit locked. Ignored by other strategies.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — HTF trend filter <select id="cfg_ELDER_HTF_FILTER"><option value="false">OFF</option><option value="true">ON</option></select>
        <small class="cfgdesc">Elder Ratchet only: optional ENTRY gate (default OFF). ON = only take a flip when the higher timeframes AGREE — M15 close &gt; EMA20(M15) AND H1 close &gt; EMA20(H1) for longs (mirrored for shorts). Part of the loop-discovered, tick-validated preset (HTF ON + slope 0.10 + session 6→18 UTC = PF 1.41 vs base 1.01 on the Jul–Dec 2026 tick replay). Exits never gated. Demo / forward-test only.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — slope min (×ATR14) <input id="cfg_ELDER_SLOPE_MIN" type="number" step="0.05" min="0" max="5">
        <small class="cfgdesc">Elder Ratchet only: optional ENTRY gate (0 = OFF, default). Require (M5 close − close[20]) / ATR14 ≥ +this for longs (≤ −this for shorts) — i.e. a minimum ATR-normalized momentum before entering. 0.10 = the validated preset value. Higher = stricter / fewer trades. Exits never gated. Demo only.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — session start (UTC hr) <input id="cfg_ELDER_SESS_START" type="number" step="1" min="-1" max="24">
        <small class="cfgdesc">Elder Ratchet only: only ENTER at or after this UTC hour (−1 = OFF / all hours, default). Paired with session end below — the window is [start, end). Validated preset = 6. Exits are never gated by the window. Demo only.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — session end (UTC hr) <input id="cfg_ELDER_SESS_END" type="number" step="1" min="-1" max="24">
        <small class="cfgdesc">Elder Ratchet only: only ENTER before this UTC hour (−1 = OFF / all hours, default). The entry window is [start, end); set both to the preset (6 → 18) to trade only the active London/NY session. Session is the backbone of the validated edge. Exits never gated. Demo only.</small></label>
      <label data-cfgstrat="ai_channels">AI Channels — clustering window (bars) <input id="cfg_AICHAN_LEN" type="number" step="1" min="5" max="250">
        <small class="cfgdesc">AI Channels only: how many recent M5 closes feed the K-means clustering (30 = validated). Bigger = longer-term trends / fewer flips. Ignored by other strategies.</small></label>
      <label data-cfgstrat="ai_channels">AI Channels — clusters (K) <input id="cfg_AICHAN_K" type="number" step="1" min="3" max="10">
        <small class="cfgdesc">AI Channels only: number of price clusters (5 = validated). More clusters push the top/bottom centroids further from price, so breakouts (flips) are rarer. Ignored by other strategies.</small></label>
      <label data-cfgstrat="ai_channels">AI Channels — NRTR trailing stop <select id="cfg_AICHAN_NRTR"><option value="false">OFF</option><option value="true">ON</option></select>
        <small class="cfgdesc">AI Channels only: optional trailing-stop EXIT (default OFF). ON = the ride also exits if price crosses a ratcheting ATR trail (running extreme −/+ ATR14 × the multiplier below), in addition to the channel flip — giving this otherwise stop-less strategy a stop. 120d real-tick: ~halves drawdown. (RWI chop filter alone was a touch better on net; the two are partly redundant.) Exits only; demo only.</small></label>
      <label data-cfgstrat="ai_channels">AI Channels — NRTR trail × ATR <input id="cfg_AICHAN_NRTR_MULT" type="number" step="0.5" min="0.5" max="10">
        <small class="cfgdesc">AI Channels only: trailing-stop distance = this × ATR14 (measured at entry). 3.5 = the tested sweet spot (wider = more room for the winner, fewer stop-outs; tighter = cuts losers sooner but clips winners). Only used when the NRTR trailing stop above is ON.</small></label>
      <label data-cfgstrat="ai_channels">AI Channels — chop filter (RWI) <select id="cfg_CHOP_AICHAN"><option value="false">OFF</option><option value="true">ON</option></select>
        <small class="cfgdesc">AI Channels only: optional trend-quality ENTRY gate using the Random Walk Index (default OFF). ON = only enter while RWI ≥ its threshold (trending); exits are never gated. In 120d real-tick research this kept ~94% of profit and roughly HALVED drawdown (and fixed the October chop). Demo only.</small></label>
      <label data-cfgstrat="elder_ratchet">Elder — chop filter (RWI) <select id="cfg_CHOP_ELDER"><option value="false">OFF</option><option value="true">ON</option></select>
        <small class="cfgdesc">Elder Ratchet only: optional trend-quality ENTRY gate using the Random Walk Index (default OFF). ON gave a risk-adjusted improvement in research (PF up, drawdown ~halved) at the cost of ~23% of profit. Exits are never gated. Demo only.</small></label>
      <label data-cfgstrat="mamba_breakout">Mamba — chop filter (TQC) <select id="cfg_CHOP_MAMBA"><option value="false">OFF</option><option value="true">ON</option></select>
        <small class="cfgdesc">Mamba only: optional trend-quality ENTRY gate using the Trend-quality Composite (default OFF). ON turned Mamba from a net loser into a net winner in 120d real-tick research (breakouts need a genuine trend). The sample is thin / back-loaded — forward-test before trusting. Exits are never gated.</small></label>
      <label data-cfgstrat="basket_scalp_ema_pullback_slow">EMA Pullback SLOW — chop filter (RWI) <select id="cfg_CHOP_PULLBACK_SLOW"><option value="false">OFF</option><option value="true">ON</option></select>
        <small class="cfgdesc">EMA Pullback SLOW only: optional trend-quality ENTRY gate using the Random Walk Index (default OFF). In a 120d real-tick SINGLE-LEG test, ON flipped it from −$55/PF0.97 to +$82/PF1.06 (positive in both halves, drawdown cut ~⅓). <b>The +edge only showed with one trade per basket</b> — set <b>Basket legs = 1</b> as well, or it is untested as a 4-leg basket. Thin edge; exits never gated; demo only.</small></label>
      <label>Chop filter — RWI threshold <input id="cfg_CHOP_RWI_MIN" type="number" step="0.1" min="0.1" max="5">
        <small class="cfgdesc">Shared RWI trend threshold used when AI Channels, Elder or EMA Pullback SLOW has its chop filter ON. 1.0 = the indicator default (price displaced further than a random walk of the same volatility). Higher = stricter / fewer trades.</small></label>
      <label>Chop filter — TQC threshold <input id="cfg_CHOP_TQC_MIN" type="number" step="1" min="0" max="100">
        <small class="cfgdesc">Shared Trend-quality Composite min score (0–100) used when Mamba has its chop filter ON. 55 = the validated high-quality cutoff for gold M5. Higher = stricter / fewer trades.</small></label>
      <label>ADX trend filter <select id="cfg_ADX_FILTER_ENABLED" onchange="showStratDesc()"><option value="true">ON</option><option value="false">OFF</option></select>
        <small class="cfgdesc">Fleet-wide ON/OFF for the ADX(14)≥30 entry filter. ON = the strategies tagged with an ADX badge below only OPEN/ADD while the market is trending (ADX above the threshold); exits never blocked. OFF = raw entries on every strategy. Which strategies carry the filter is shown per-strategy in the box above. Backtest-chosen; the &gt;1 PFs are unvalidated until tick-replay.</small></label>
      <label data-cfgstrat="supertrend_ai">SuperTrend AI — flip exit <select id="cfg_STAI_FLIP_EXIT"><option value="true">ON</option><option value="false">OFF</option></select>
        <small class="cfgdesc">SuperTrend AI only: ON = close the WHOLE basket the moment the signal flips against it (one scalp per signal, cut on the flip). OFF = hold to the profit target / basket stop like the clip scalpers. Applied live. <b>NOTE:</b> only net-positive at 1 leg — set Basket legs = 1 when this is ON.</small></label>
      <label data-cfgstrat="supertrend_ai">SuperTrend AI — min signal strength <input id="cfg_STAI_STRENGTH_MIN" type="number" step="1" min="0" max="10">
        <small class="cfgdesc">SuperTrend AI only: only OPEN a basket when the signal's strength (the 0–9 tag number) is ≥ this. <b>0 = take every signal.</b> Entries only — it never blocks an exit, and a weak flip still cuts an open basket. Higher = more selective/rarer (≈26% of signals are ≥4, ≈4% are ≥6). Applied live.</small></label>
      <label data-cfgstrat="martingale_grid">Martingale — lot progression <select id="cfg_MG_PROGRESSION"><option value="x2">×2 geometric (0.01,0.02,0.04,0.08…)</option><option value="x1.5">×1.5 geometric</option><option value="linear">linear +base (0.01,0.02,0.03…)</option></select>
        <small class="cfgdesc">Martingale Grid only: how each deeper leg is sized (base = LOT). <b>×2</b> = video-exact, closes on the smallest bounce, biggest blow-up risk (6 legs = 0.63 lots). <b>×1.5</b> = middle. <b>linear</b> = mildest (6 legs = 0.21 lots) but needs a real reversal to close. Applied live.</small></label>
      <label data-cfgstrat="martingale_grid">Martingale — grid step ($) <input id="cfg_MG_GRID_STEP" type="number" step="0.1" min="0.1">
        <small class="cfgdesc">Martingale Grid only: add the next (bigger) leg each time price moves this many $ AGAINST the basket, from the deepest entry. Smaller = adds faster / deeper stack sooner. Applied live.</small></label>
      <label data-cfgstrat="martingale_grid">Martingale — max legs <input id="cfg_MG_MAX_LEGS" type="number" step="1" min="1" max="20">
        <small class="cfgdesc">Martingale Grid only: HARD cap on legs per basket — the only automatic brake when the stop is OFF. With ×2, 6 legs = 0.63 lots total (a $10 adverse move = −$630 floating). Applied live.</small></label>
      <label data-cfgstrat="martingale_grid">Martingale — TP base ($/0.01) <input id="cfg_MG_BASE_PROFIT" type="number" step="0.5" min="0.5">
        <small class="cfgdesc">Martingale Grid only: the $ a lone 0.01 leg would bank. The live basket target SCALES with total lots: target = this × (total_lots / LOT). So 7 legs-worth of lots → 7× this. Applied live.</small></label>
      <label data-cfgstrat="martingale_grid">Martingale — basket stop ($, 0 = off) <input id="cfg_MG_BASKET_STOP" type="number" step="1" max="0">
        <small class="cfgdesc">Martingale Grid only: OPTIONAL hard floating-$ floor at which the whole basket is cut (NEGATIVE, e.g. −100). <b>0 = OFF</b> (default) — no auto-exit, a one-way move rides the growing stack until margin call. Demo only.</small></label>
      <label data-cfgstrat="martingale_grid">Martingale — DI chop filter <select id="cfg_MG_DI_FILTER"><option value="false">OFF</option><option value="true">ON (chop only)</option></select>
        <small class="cfgdesc">Martingale Grid only: <b>OFF = default</b>. ON = only open a new basket while the DMI DI+/DI− lines are TANGLED (|gap| below the threshold = ranging/chop), the one regime the martingale survives. Note: backtests show this trades LESS, not more profitably (it can't tell chop-that-stays from chop-that-breaks) — a knob to experiment with, not a fix.</small></label>
      <label data-cfgstrat="martingale_grid">Martingale — DI tangle threshold <input id="cfg_MG_DI_THRESH" type="number" step="1" min="1" max="100">
        <small class="cfgdesc">Martingale Grid only: the |DI+ − DI−| below which the lines count as "tangled" (chop). Smaller = stricter (only dead-flat chop). Default 12. Only used when the DI chop filter is ON.</small></label>
      <label data-cfgstrat="escalating_basket">Escalating — base legs (burst) <input id="cfg_EB_BASE_LEGS" type="number" step="1" min="1" max="12">
        <small class="cfgdesc">Escalating Basket only: how many equal legs the FIRST basket opens at once (default 3 × 0.01). Every leg in a basket is the same lot; the whole burst opens together and closes together.</small></label>
      <label data-cfgstrat="escalating_basket">Escalating — legs added per win <input id="cfg_EB_LEG_STEP" type="number" step="1" min="0" max="5">
        <small class="cfgdesc">Escalating Basket only: extra legs added to the NEXT basket after each WIN (default +1): 3 → 4 → 5 → 6 … Capped at max legs. 0 = legs never grow (only the lot does).</small></label>
      <label data-cfgstrat="escalating_basket">Escalating — lot × per win <input id="cfg_EB_LOT_MULT" type="number" step="0.1" min="1" max="5">
        <small class="cfgdesc">Escalating Basket only: lot multiplier applied to the NEXT basket after each WIN (default ×2): 0.01 → 0.02 → 0.04 → 0.08 … Capped at max lot. 1.0 = lot never grows.</small></label>
      <label data-cfgstrat="escalating_basket">Escalating — TP base ($/0.01) <input id="cfg_EB_BASE_PROFIT" type="number" step="0.5" min="0.5">
        <small class="cfgdesc">Escalating Basket only: scaled target — basket closes on a ~$1 favorable move, banking total-lots × ~$100 (0.03→$3, 0.08→$8, 0.20→$20…). Higher = waits for a bigger move / bigger bank.</small></label>
      <label data-cfgstrat="escalating_basket">Escalating — max legs <input id="cfg_EB_MAX_LEGS" type="number" step="1" min="1" max="40">
        <small class="cfgdesc">Escalating Basket only: hard cap on legs after a long win streak (default 12). Stops the burst growing without limit.</small></label>
      <label data-cfgstrat="escalating_basket">Escalating — max lot <input id="cfg_EB_MAX_LOT" type="number" step="0.01" min="0.01">
        <small class="cfgdesc">Escalating Basket only: hard cap on the per-leg lot after a long win streak (default 1.0). Caps the biggest single order.</small></label>
      <label data-cfgstrat="escalating_basket">Escalating — basket stop ($, 0 = off) <input id="cfg_EB_BASKET_STOP" type="number" step="1" max="0">
        <small class="cfgdesc">Escalating Basket only: OPTIONAL hard $ floor at which a losing burst is cut (NEGATIVE). <b>0 = OFF</b> (default). <b>Note:</b> a loss only registers (and the reset-on-loss only fires) if a basket actually closes red — so with this OFF a losing burst just waits for a retrace and never resets the level.</small></label>
      <label data-cfgstrat="escalating_basket">Escalating — reset after a loss <select id="cfg_EB_RESET_ON_LOSS"><option value="true">YES (back to base)</option><option value="false">NO (keep size)</option></select>
        <small class="cfgdesc">Escalating Basket only: YES = drop back to the first basket (3 × 0.01) after a losing basket. NO = stay at the level it reached. (Only matters when a basket closes red — see the basket stop note above.)</small></label>
      <label data-cfgstrat="escalating_basket">Escalating — balance gate ($ move, 0 = off) <input id="cfg_EB_GUARD_MOVE" type="number" step="1" min="0">
        <small class="cfgdesc">Escalating Basket only: a win only steps UP a level if the live balance can absorb a $-this adverse move at the NEXT level's size (need = next total-lots × $100 × this). Otherwise it HOLDS the level and keeps banking until the balance grows into it. e.g. 15 → on a $150 balance it rides 4×0.02 (need $120) but holds before 5×0.04 (need $300). <b>0 = OFF</b> (always step up on a win). Applied live.</small></label>
      <label data-cfgstrat="ma200_retest">MA200 — timeframe <select id="cfg_MA200R_TF"><option>M1</option><option>M5</option><option>M15</option><option>M30</option><option>H1</option></select>
        <small class="cfgdesc">MA200 Retest only: timeframe for ALL signals (MA, ATR, DMI, retest). <b>M15 is the validated default</b> (PF 1.24, 4/4 quarters); M5 also passes but weaker.</small></label>
      <label data-cfgstrat="ma200_retest">MA200 — MA period <input id="cfg_MA200R_MA_PERIOD" type="number" step="1" min="20" max="500">
        <small class="cfgdesc">MA200 Retest only: SMA period for the trend regime (above = longs only, below = shorts only). Default 200.</small></label>
      <label data-cfgstrat="ma200_retest">MA200 — retest lookback (bars) <input id="cfg_MA200R_RETEST_LOOK" type="number" step="1" min="1" max="30">
        <small class="cfgdesc">MA200 Retest only: how many recent bars the pullback-to-MA is measured over. Default 5.</small></label>
      <label data-cfgstrat="ma200_retest">MA200 — retest distance (×ATR) <input id="cfg_MA200R_RETEST_ATR" type="number" step="0.1" min="0.1" max="5">
        <small class="cfgdesc">MA200 Retest only: a "retest" counts when price came within this × ATR of the MA. Default 0.5.</small></label>
      <label data-cfgstrat="ma200_retest">MA200 — stop cap (×ATR) <input id="cfg_MA200R_STOP_ATR" type="number" step="0.1" min="0.2" max="10">
        <small class="cfgdesc">MA200 Retest only: initial stop = max(pullback swing, entry − this×ATR). <b>1.5 is the tuned floor</b> (best PF + 4/4 folds); tighter clips winners, wider grows the tail. Applied live.</small></label>
      <label data-cfgstrat="ma200_retest">MA200 — ATR period <input id="cfg_MA200R_ATR_PERIOD" type="number" step="1" min="2" max="100">
        <small class="cfgdesc">MA200 Retest only: ATR period for stop sizing + retest distance. Default 14.</small></label>
      <label data-cfgstrat="ma200_retest">MA200 — DI period <input id="cfg_MA200R_DI_PERIOD" type="number" step="1" min="2" max="100">
        <small class="cfgdesc">MA200 Retest only: period of the DMI DI+/DI− lines used for the conviction filter. Default 14.</small></label>
      <label data-cfgstrat="ma200_retest">MA200 — DI-gap conviction <select id="cfg_MA200R_DI_GAP"><option value="true">ON (require widening gap)</option><option value="false">OFF</option></select>
        <small class="cfgdesc">MA200 Retest only: ON = only enter when the DMI DI lines agree with the trend AND the gap is WIDENING (strong conviction) — the filter that saved the weakest walk-forward quarter. OFF = enter on the retest+candle alone.</small></label>
      <label data-cfgstrat="di_trend_scalp">DI Scalp — timeframe <select id="cfg_DISCALP_TF"><option>M1</option><option>M5</option><option>M15</option><option>M30</option><option>H1</option></select>
        <small class="cfgdesc">DI Trend Scalp only: timeframe for the DMI DI-line / ADX trend signal. Default M5.</small></label>
      <label data-cfgstrat="di_trend_scalp">DI Scalp — DI/ADX period <input id="cfg_DISCALP_DI_PERIOD" type="number" step="1" min="2" max="100">
        <small class="cfgdesc">DI Trend Scalp only: period of the DMI DI+/DI− lines and ADX. Default 14 (matches the charted indicator).</small></label>
      <label data-cfgstrat="di_trend_scalp">DI Scalp — ADX minimum <input id="cfg_DISCALP_ADX_MIN" type="number" step="1" min="0" max="100">
        <small class="cfgdesc">DI Trend Scalp only: only open a basket when ADX is above this (trending, not chop). Default 20. Set 0 to disable the ADX gate.</small></label>
      <label data-cfgstrat="di_trend_scalp">DI Scalp — slope lookback (bars) <input id="cfg_DISCALP_SLOPE_BARS" type="number" step="1" min="1" max="20">
        <small class="cfgdesc">DI Trend Scalp only: how many bars the DI-gap SLOPE ("which line is rising") is measured over. The side flips when this slope turns over — on a flip the basket closes and REVERSES to scalp the new side. Smaller = flips faster (whippier); larger = smoother/slower. Default 3.</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — timeframe <select id="cfg_DISCROSS_TF"><option>M1</option><option>M5</option><option>M15</option></select>
        <small class="cfgdesc">DI Live Cross only: timeframe for the DMI DI lines. Read on the LIVE (forming) bar so it reacts intrabar like your chart. Default M5.</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — DI period <input id="cfg_DISCROSS_DI_PERIOD" type="number" step="1" min="2" max="100">
        <small class="cfgdesc">DI Live Cross only: period of the DMI DI+/DI− lines. Default 14 (matches the charted indicator). Side = whichever line is on top; it flips the instant the lines cross.</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — ADX filter <select id="cfg_DISCROSS_USE_ADX"><option value="false">OFF (flip on every cross)</option><option value="true">ON (only open when trending)</option></select>
        <small class="cfgdesc">DI Live Cross only: OFF (default) = open/flip purely on the DI line cross. ON = only OPEN a new basket when ADX is above the minimum below (keeps it out of dead chop). The ADX filter gates OPENS only — a cross ALWAYS closes an open basket either way.</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — ADX minimum <input id="cfg_DISCROSS_ADX_MIN" type="number" step="1" min="0" max="100">
        <small class="cfgdesc">DI Live Cross only: used only when the ADX filter above is ON — new baskets open only while ADX exceeds this. Default 20.</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — exit mode <select id="cfg_DISCROSS_FLAT_ON_TURN"><option value="false">FLIP (reverse to the other side on a turn)</option><option value="true">FLAT (close & sit out until a line rises)</option></select>
        <small class="cfgdesc">DI Live Cross only. FLIP (default) = on a cross/turn, close and reverse to the opposite side. FLAT (the momentum-gate idea) = only hold a basket while the DOMINANT DI line is RISING; when it turns down, close and go FLAT — do NOT flip. Stay out (no new baskets) until a DI line is rising again, then trade that side (green rising → BUY, red rising → SELL). FLAT overrides turn-flip / confirm-both-lines / flip-cooldown below. Idea: sit out the choppy turning zones instead of flip-flopping through them.</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — flip on leading-line turn <select id="cfg_DISCROSS_TURN_FLIP"><option value="true">ON (flip when the on-top line peaks)</option><option value="false">OFF (flip only on a cross)</option></select>
        <small class="cfgdesc">DI Live Cross only: ON (default) = also flip the moment the LEADING line (whichever is on top) reverses its own direction — red on top stops rising and starts falling → flip to BUY, BEFORE the lines cross. Catches the peak/trough early. OFF = flip only when the two lines actually cross (later, but steadier).</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — turn sensitivity (candles) <input id="cfg_DISCROSS_TURN_BARS" type="number" step="1" min="1" max="20">
        <small class="cfgdesc">DI Live Cross only: how many candles back the bot looks to tell if the leading line is going up or down, for the turn-flip above. FEWER candles = MORE sensitive (flips on the smallest wiggle); MORE candles = less sensitive (waits for a clearer peak/turn). Default 2.</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — confirm with both lines <select id="cfg_DISCROSS_CONFIRM_CONVERGE"><option value="false">OFF (flip on the top line alone)</option><option value="true">ON (both lines must converge)</option></select>
        <small class="cfgdesc">DI Live Cross only, applies to the turn-flip: OFF (default) = flip as soon as the top line rolls over. ON = ALSO require the other (bottom) line to turn TOWARD it — red on top turns down AND green turns up → flip; if green just keeps falling while red dips, HOLD (no flip). Fewer, better-confirmed flips; less whipsaw, but a touch later.</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — de-risk unconfirmed turn <select id="cfg_DISCROSS_CAUTION_TRIM"><option value="false">OFF (keep stacking to max legs)</option><option value="true">ON (cap legs when a turn isn't confirmed)</option></select>
        <small class="cfgdesc">DI Live Cross only. The caution case: the top line rolls over against your basket but the bottom line does NOT converge (they keep running the same way — a possible reversal building). When ON, the basket stops adding legs and is capped at the leg count below, so less size is carried into that building move. It does NOT close legs already open (the engine closes whole baskets) — it just freezes growth until the lines resolve (flip or re-align).</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — caution leg cap <input id="cfg_DISCROSS_CAUTION_LEGS" type="number" step="1" min="1" max="20">
        <small class="cfgdesc">Max legs allowed while in that caution window (used only when de-risk is ON). Default 2. Lower = more cautious (carry less size into a possible reversal); must be ≤ the strategy's max legs (6).</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — reopen cooldown (seconds) <input id="cfg_DISCROSS_REOPEN_COOLDOWN" type="number" step="1" min="0" max="3600">
        <small class="cfgdesc">DI Live Cross only — the DE-CHURN control. After ANY basket closes (target / flip / flat / stop), WAIT this many seconds before opening a new basket. 0 = reopen immediately (default). This attacks the open → +$2 target → instant-reopen cycle that generates most of the churn/spread-bleed. Higher = far fewer baskets, but you may miss the first part of a fresh move.</small></label>
      <label data-cfgstrat="di_cross_scalp">DI Cross — flip cooldown (seconds) <input id="cfg_DISCROSS_FLIP_COOLDOWN" type="number" step="1" min="0" max="3600">
        <small class="cfgdesc">DI Live Cross only — the DE-WHIPSAW control. The opposite (flip) signal must hold continuously this many SECONDS on the live bar before the basket actually flips. 0 = off (flip the instant the line crosses/turns — pure repaint, whipsaws hard on real ticks). A wiggle that reverts before the time is up resets the timer, so only a sustained turn flips. While a flip is pending the basket freezes (no new legs; the +$2 target / stop still close it). Higher = fewer whipsaw flips but a later, laggier flip.</small></label>
      <label data-cfgstrat="di_cross_flat di_cross_recovery">DI Cross FLAT — timeframe <select id="cfg_DIFLAT_TF"><option>M1</option><option>M5</option><option>M15</option></select>
        <small class="cfgdesc">DI Live Cross FLAT only — timeframe for the DMI lines. M15 (default) tested best (slower bars = far less whipsaw).</small></label>
      <label data-cfgstrat="di_cross_flat di_cross_recovery">DI Cross FLAT — DI period <input id="cfg_DIFLAT_DI_PERIOD" type="number" step="1" min="2" max="100">
        <small class="cfgdesc">DI Live Cross FLAT only — DMI DI-line period (14 matches the charted indicator).</small></label>
      <label data-cfgstrat="di_cross_flat di_cross_recovery">DI Cross FLAT — turn sensitivity (candles) <input id="cfg_DIFLAT_TURN_BARS" type="number" step="1" min="1" max="20">
        <small class="cfgdesc">DI Live Cross FLAT only — candles over which the dominant line's slope is judged rising/falling. FEWER = more sensitive (closes to flat on the smallest dip); MORE = steadier (waits for a clearer turn). Default 2.</small></label>
      <label data-cfgstrat="di_cross_flat di_cross_recovery">DI Cross FLAT — reopen cooldown (seconds) <input id="cfg_DIFLAT_REOPEN_COOLDOWN" type="number" step="1" min="0" max="3600">
        <small class="cfgdesc">DI Live Cross FLAT only — wait this many seconds after a basket closes before opening the next. 0 = reopen at once (default; tested best when paired with a daily profit target). Higher = fewer baskets.</small></label>
      <label data-cfgstrat="di_cross_flat">DI Cross FLAT — ADX filter <select id="cfg_DIFLAT_USE_ADX"><option value="false">OFF (trade whenever a line is rising)</option><option value="true">ON (only open when ADX is high)</option></select>
        <small class="cfgdesc">DI Live Cross FLAT only — OFF (default) opens whenever the dominant line is rising. ON only opens a new basket while ADX exceeds the minimum below (keeps it out of dead chop). Gates OPENS only.</small></label>
      <label data-cfgstrat="di_cross_flat">DI Cross FLAT — ADX minimum <input id="cfg_DIFLAT_ADX_MIN" type="number" step="1" min="0" max="100">
        <small class="cfgdesc">DI Live Cross FLAT only — used only when the ADX filter above is ON. New baskets open only while ADX exceeds this. Default 20.</small></label>
      <label data-cfgstrat="di_cross_flat">DI Cross FLAT — baskets per rising run <input id="cfg_DIFLAT_MAX_PER_RUN" type="number" step="1" min="0" max="20">
        <small class="cfgdesc">DI Live Cross FLAT only — the DE-CHURN lever that tested best. Max BASKETS to open in one rising-momentum leg: 1 (default) = take a single basket per rising phase, then stay flat until the line turns and a NEW rise begins; 2 = allow two; 0 = unlimited (keep re-opening while it rises). A basket still stacks its own 3–6 legs — this caps the number of baskets, not legs. Use this INSTEAD of a daily profit target (they fight — a daily target needs many small baskets to fill).</small></label>
      <label data-cfgstrat="di_cross_recovery">DI Recovery — session start (PKT hour) <input id="cfg_DIREC_START_HOUR" type="number" step="1" min="0" max="23">
        <small class="cfgdesc">DI Live Cross Recovery only — the hour (Pakistan time, UTC+5) to START opening baskets each day. 8 = 8am PKT. Nothing opens before this.</small></label>
      <label data-cfgstrat="di_cross_recovery">DI Recovery — force-flat at (PKT hour) <input id="cfg_DIREC_FLAT_HOUR" type="number" step="1" min="1" max="24">
        <small class="cfgdesc">DI Live Cross Recovery only — the hour (PKT) to FORCE-FLAT: close everything (win or lose) and stop for the day, so no stuck recovery is carried into the risky afternoon/news. 14 = 2pm PKT (tested best). 24 = never force-flat (dangerous — the full −$287 drawdown). Keep a tight morning window.</small></label>
      <label data-cfgstrat="mamba_breakout">Mamba — exit mode <select id="cfg_MAMBA_EXIT_MODE"><option value="rr">RR target only</option><option value="ride">Ride to opposite breakout only</option><option value="both">Both — whichever first</option></select>
        <small class="cfgdesc">Mamba 1-min Breakout only — how a position exits. RR = take the fixed 1:RR target. Ride = hold until the opposite 1m breakout (ride the move). Both = close on whichever comes first. The tight stop always applies. (Testing: all three land at a breakeven ~PF 1.0 — demo only.)</small></label>
      <label data-cfgstrat="mamba_breakout">Mamba — reward:risk (RR) <input id="cfg_MAMBA_RR" type="number" step="0.5" min="0.5" max="20">
        <small class="cfgdesc">Mamba — the fixed target = this × the stop distance (used in RR and Both modes). 4 = 1:4. Bigger RR = fewer, bigger wins.</small></label>
      <label data-cfgstrat="mamba_breakout">Mamba — breakout lookback (bars) <input id="cfg_MAMBA_K" type="number" step="1" min="3" max="60">
        <small class="cfgdesc">Mamba — the 1m close must break the highest high / lowest low of the prior this-many 1m bars. 15 = default.</small></label>
      <label data-cfgstrat="mamba_breakout">Mamba — stop size (× ATR) <input id="cfg_MAMBA_STOP_ATR" type="number" step="0.1" min="0.1" max="10">
        <small class="cfgdesc">Mamba — the tight stop = this × ATR(14) on the 1m timeframe. 1.5 = default.</small></label>
      <label data-cfgstrat="mamba_breakout">Mamba — session start (PKT hour) <input id="cfg_MAMBA_START_HOUR" type="number" step="1" min="0" max="23">
        <small class="cfgdesc">Mamba — the hour (Pakistan time, UTC+5) to START taking entries. 8 = 8am PKT (London open). The 8am–2pm PKT (London) window lifts PF from ~1.0 all-hours to ~1.3, because gold breakouts follow through in London and false-break in the Asian/US-afternoon chop. Set 0 (with force-flat 24) for all hours.</small></label>
      <label data-cfgstrat="mamba_breakout">Mamba — force-flat at (PKT hour) <input id="cfg_MAMBA_FLAT_HOUR" type="number" step="1" min="1" max="24">
        <small class="cfgdesc">Mamba — the hour (PKT) to FORCE-FLAT (close any open trade) and stop opening for the day. 14 = 2pm PKT (tested best). 24 = never (all-hours, breakeven). Pair with the engine daily profit target ($15 tested best).</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — Lot_start <input id="cfg_GRIDH_LOT_START" type="number" step="0.01" min="0.01" max="100">
        <small class="cfgdesc">⚠️ Grid Hunter (ACCOUNT-KILLER replica of Gold Hunter V9, DEMO ONLY). EA "Lot_start" — base lot per leg. 0.01 = EA default.</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — Lot_multiplier <input id="cfg_GRIDH_LOT_MULT" type="number" step="0.1" min="1" max="10">
        <small class="cfgdesc">EA "Lot_multiplier" — 1.0 = flat lot (EA default). &gt;1 = martingale (lot grows each leg = far more dangerous).</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — Take_profit_combined_in_pips <input id="cfg_GRIDH_TP_PIPS" type="number" step="1" min="1" max="100000">
        <small class="cfgdesc">EA "Take_profit_combined_in_pips" — combined profit (in pips) at which a side closes its whole basket and re-seeds. 420 = EA default (= ~$0.42 at pip 0.001 → fast churn).</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — Pip_step_in_pips <input id="cfg_GRIDH_STEP_PIPS" type="number" step="1" min="1" max="100000">
        <small class="cfgdesc">EA "Pip_step_in_pips" — adverse move (in pips) before adding a leg to a side. 1020 = EA default (= ~$1.02 at pip 0.001).</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — Max_orders (per side) <input id="cfg_GRIDH_MAX_ORDERS" type="number" step="1" min="1" max="500">
        <small class="cfgdesc">EA "Max_orders" — leg cap per side. 10 = current EA value (unbounded risk = higher caps blow up faster).</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — pip value (price per pip) <input id="cfg_GRIDH_PIP_VALUE" type="number" step="0.0001" min="0.00001" max="10">
        <small class="cfgdesc">Converts the EA's "pips" to price for this symbol. 3-digit XAUUSDm = 0.001 (so TP 420 = $0.42, step 1020 = $1.02). Lower it if the real EA churns faster than this replica.</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — add mode <select id="cfg_GRIDH_SPAM"><option value="true">SPAM (every tick, up to Max_orders) — the real EA</option><option value="false">STEP (add only on a Pip_step move)</option></select>
        <small class="cfgdesc">How fast it opens legs. SPAM = the decoded real EA (adds up to Max_orders per side on every tick, ~every 280ms). STEP = a proper grid (adds only after a Pip_step adverse move).</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — take-profit mode <select id="cfg_GRIDH_PER_LEG_TP"><option value="true">PER-LEG (close each leg at its own TP) — the real EA</option><option value="false">COMBINED (close a whole side at a combined TP)</option></select>
        <small class="cfgdesc">PER-LEG = the real EA (closes each position at its own small profit, median +$0.19, 66% win). COMBINED = close a side when its total profit hits the target.</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — per-side stop ($, 0 = off) <input id="cfg_GRIDH_BASKET_STOP" type="number" step="1" max="0">
        <small class="cfgdesc">Grid Hunter — "bound it later" knob: cut a side when its combined loss hits this (NEGATIVE $). 0 = OFF = raw EA (unbounded). Adding a stop removes the fake returns (reveals PF ~0.7).</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — session start (PKT hour) <input id="cfg_GRIDH_START_HOUR" type="number" step="1" min="0" max="23">
        <small class="cfgdesc">Grid Hunter — optional PKT session start. 0 (with force-flat 24) = all hours = raw EA.</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — force-flat at (PKT hour) <input id="cfg_GRIDH_FLAT_HOUR" type="number" step="1" min="1" max="24">
        <small class="cfgdesc">Grid Hunter — optional PKT force-flat hour. 24 = never = raw EA. (In testing a window only DELAYS the blow-up, it doesn't prevent it.)</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — direction mode <select id="cfg_GRIDH_DIR_MODE"><option value="auto">AUTO (prev swing H/L breakout + EMA) — the decoded EA</option><option value="buy">BUY only (force one side)</option><option value="sell">SELL only (force one side)</option></select>
        <small class="cfgdesc">How the ONE committed side is chosen — the real EA never hedges (3954 live opens were 100% one side). AUTO = break of the previous swing HIGH while price is above the EMA → commit BUY; break of the previous swing LOW while below the EMA → commit SELL; no clean break → stay flat. BUY/SELL = force one side like an EA set that way. The side is HELD until the basket goes flat, then re-picked.</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — signal timeframe <select id="cfg_GRIDH_SIGNAL_TF"><option>M1</option><option>M5</option><option>M15</option><option>M30</option><option>H1</option></select>
        <small class="cfgdesc">Timeframe for the swing high/low + EMA that pick the side (AUTO only). M5 = default.</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — EMA trend period <input id="cfg_GRIDH_EMA_PERIOD" type="number" step="1" min="2" max="500">
        <small class="cfgdesc">EMA on the signal timeframe. AUTO commits BUY only while price is ABOVE it and SELL only while BELOW it, so the one side stays aligned with the trend. 50 = default.</small></label>
      <label data-cfgstrat="grid_hunter">Grid Hunter — swing strength (bars each side) <input id="cfg_GRIDH_SWING_STRENGTH" type="number" step="1" min="1" max="10">
        <small class="cfgdesc">Fractal strength: a swing high/low needs this many bars lower/higher on EACH side to count. Higher = fewer, more significant swings (later but cleaner breakouts). 2 = default.</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — signal timing <select id="cfg_STAIV2_SIGNAL_MODE"><option value="close">Candle close (confirmed, non-repaint)</option><option value="intrabar">Intrabar (live flash, like the indicator)</option></select>
        <small class="cfgdesc">When a stop-cross counts as a signal. CLOSE = act on the confirmed bar close (matches the indicator's permanent signals, no repaint). INTRABAR = act the instant live price crosses the stop (the indicator's live flash) — earlier but it can repaint/whipsaw.</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — structure <select id="cfg_STAIV2_STRUCTURE"><option value="single">Single position</option><option value="basket">Basket (stack legs)</option></select>
        <small class="cfgdesc">SINGLE = one position per signal (positive-skew friendly). BASKET = stack up to the leg count below, closing the whole basket at the fixed target.</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — entry: stop must be STEPPING <select id="cfg_STAIV2_REQUIRE_STEP"><option value="true">ON (skip flat / chop)</option><option value="false">OFF</option></select>
        <small class="cfgdesc">ON = only OPEN while the trailing stop is stepping in the trade's direction (price making new extremes). Skips flat/consolidation bars where a fresh entry tends to get caught by a reversal. Never blocks an exit.</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — entry: DI confirmation <select id="cfg_STAIV2_DI_FILTER"><option value="true">ON</option><option value="false">OFF</option></select>
        <small class="cfgdesc">ON = only OPEN when the DMI gap is widening in the trade's direction (the trend's own DI line strengthening, not rolling over). Blocks the case where the stop says "sell" at the lows while sellers are already exhausting. Entries only.</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — DI timeframe <select id="cfg_STAIV2_DI_TF"><option>M1</option><option>M5</option><option>M15</option><option>M30</option><option>H1</option></select>
        <small class="cfgdesc">Timeframe for the DI confirmation (used only when DI confirmation is ON). M5 = default.</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — DI period <input id="cfg_STAIV2_DI_PERIOD" type="number" step="1" min="2" max="100">
        <small class="cfgdesc">DMI DI+/DI- period for the confirmation. 14 = default (matches the charted indicator).</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — basket legs <input id="cfg_STAIV2_MAX_LEGS" type="number" step="1" min="1" max="20">
        <small class="cfgdesc">Legs per basket (only used when structure = basket). 6 = default. Exit is the standard Basket profit target / Basket stop / Trailing above — NOT the flip.</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — flat-section reversion <select id="cfg_STAIV2_FLAT_REVERSION"><option value="off">OFF (sit out when the stop is flat)</option><option value="converge">CONVERGENCE (lines come together → fade the trend)</option><option value="cross">CROSS (lines actually cross → trade the new side)</option></select>
        <small class="cfgdesc">When the stop is FLAT (stepping filter would sit out), instead open a reversion trade. CONVERGENCE = open a COUNTERTREND fade once the DMI DI+/DI- lines come CLOSE together (within the gap below) AND are still narrowing. CROSS = wait for the lines to actually CROSS, then trade the side taking control. Countertrend/experimental — validate by backtest before trusting live. OFF = just wait (default).</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — DI convergence gap <input id="cfg_STAIV2_DI_CONVERGE_GAP" type="number" step="0.5" min="0.1" max="100">
        <small class="cfgdesc">CONVERGENCE mode only: the |DI+ − DI−| below which the lines count as "converged". Smaller = stricter (lines must be nearly touching). 8 = default. Unused in CROSS / OFF.</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — session start (PKT hour) <input id="cfg_STAIV2_START_HOUR" type="number" step="1" min="0" max="23">
        <small class="cfgdesc">Hour (Pakistan time, UTC+5) to START opening. Nothing opens before this. 0 with force-flat 24 = all hours (window off). Set 8 for the 8am–2pm London window (backtest: turns the config from losing to positive).</small></label>
      <label data-cfgstrat="supertrend_ai_v2">ST-AI v2 — force-flat at (PKT hour) <input id="cfg_STAIV2_FLAT_HOUR" type="number" step="1" min="1" max="24">
        <small class="cfgdesc">Hour (PKT) to FORCE-FLAT (close everything) and stop for the day. 14 = 2pm PKT. 24 = never. Use 8 / 14 together for the London window.</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — per-leg TP ($ net) <input id="cfg_BRKSCALP_TP" type="number" step="0.05" min="0.05" max="50">
        <small class="cfgdesc">DI + Breakout Scalper only: net profit each independent 0.01 leg banks before reopening. 0.50 = default. (MT5 profit is net of spread.) WARNING: a capped win with no loss cap is a proven negative-skew trap on gold.</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — loss handling <select id="cfg_BRKSCALP_LOSS_MODE"><option value="flip">FLIP (close & reverse on a signal flip)</option><option value="stop">STOP (per-leg $ stop)</option><option value="off">OFF (no stop — ride to TP)</option></select>
        <small class="cfgdesc">DI + Breakout Scalper only: how a LOSING leg exits. FLIP = close all legs when the DI/prob signal reverses, then trade the new side. STOP = cut each leg at the $ stop below. OFF = no stop, a leg only closes at +TP (can ride deep / get stuck — the trap). FLIP is the safest. (FLIP is ignored when Bidirectional fill is ON.)</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — bidirectional fill <select id="cfg_BRKSCALP_BIDIR"><option value="false">OFF (one direction per basket)</option><option value="true">ON (each leg uses the live direction)</option></select>
        <small class="cfgdesc">DI + Breakout Scalper only: how the per-tick fill reacts when the signal changes mid-fill. OFF = all legs share the basket's original direction; if the signal flips while filling it STOPS adding (holds the open legs). ON = each new leg opens in the direction calculated AT THAT TICK, so if the signal flips after 2 BUY legs the 3rd+ open as SELL — the basket then holds BUY and SELL legs together, each banking +TP independently. Needs a HEDGING account (this demo is one) and overrides the FLIP loss mode.</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — break-even arm ($) <input id="cfg_BRKSCALP_BE_ARM" type="number" step="0.5" min="0" max="1000">
        <small class="cfgdesc">DI + Breakout Scalper only: break-even basket exit. Combined P&amp;L = banked (closed legs) + floating (open legs). Once that combined figure has PEAKED at &gt;= this ($), the bot arms a trail-to-break-even on the WHOLE basket. Then if it falls back to the level below, it closes EVERY leg at once — so a basket that banked a cushion and then got trapped (range / hedged legs) exits at ~scratch instead of giving the cushion back and bleeding. Cool-off is 0 so a fresh basket opens next tick (keeps scalping). 1.0 = default. 0 = OFF.</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — break-even close level ($) <input id="cfg_BRKSCALP_BE_LEVEL" type="number" step="0.1" min="-1000" max="1000">
        <small class="cfgdesc">DI + Breakout Scalper only: once the break-even exit is armed (see above), close ALL legs when combined P&amp;L falls to &lt;= this ($). 0 = exact break-even (default). +0.20 locks a small profit (covers costs); a small negative (e.g. -0.50) gives the swing a little room before scratching. Ignored when break-even arm = 0.</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — add-on gate ($ profit) <input id="cfg_BRKSCALP_ADD_GATE" type="number" step="0.05" min="-100" max="50">
        <small class="cfgdesc">DI + Breakout Scalper only: PROFIT-GATED fill — does NOT open the N legs at once. The next leg in a direction opens only once the most recent leg ALREADY open in that direction is in profit &gt;= this ($). So it opens one, waits for it to go green, then opens the next — a stalling move never stacks the whole basket, so when the trend reverses you're holding fewer legs (less stuck). A fresh direction (after a bidirectional flip) opens immediately, so the bot keeps scalping the new side. 0.10 = default. 0 = wait for breakeven. Set NEGATIVE (e.g. -1) to turn the gate OFF (fill one-per-tick with no wait).</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — per-leg stop ($, neg) <input id="cfg_BRKSCALP_STOP" type="number" step="0.5" max="0">
        <small class="cfgdesc">DI + Breakout Scalper only: hard per-leg stop (NEGATIVE $), used ONLY when loss handling = STOP. −1.0 = default. Ignored in FLIP / OFF.</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — DI period <input id="cfg_BRKSCALP_DI_PERIOD" type="number" step="1" min="2" max="100">
        <small class="cfgdesc">DI + Breakout Scalper only: DMI DI+/DI− period, read on the LIVE forming bar for near-real-time turns. 14 = default (matches the charted indicator).</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — turn sensitivity (bars) <input id="cfg_BRKSCALP_SLOPE_BARS" type="number" step="1" min="1" max="20">
        <small class="cfgdesc">DI + Breakout Scalper only: how many bars back the top DI line's slope is judged "rising vs turning down". FEWER = more sensitive (flips earlier/whippier); MORE = steadier. 2 = default.</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — converge gap <input id="cfg_BRKSCALP_CONVERGE_GAP" type="number" step="0.5" min="0.1" max="100">
        <small class="cfgdesc">DI + Breakout Scalper only: the |DI+ − DI−| below which the lines count as "converging" (triggers the fade toward the bottom line). 8 = default.</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — probability min (%) <input id="cfg_BRKSCALP_PROB_MIN" type="number" step="1" min="0" max="100">
        <small class="cfgdesc">DI + Breakout Scalper only: the probability meter on the matching side must be >= this % or NO trade. 60 = default. NOTE: the meter is a near-constant base rate (~67 after green / ~71 after red), so this mostly just requires the last candle to be the trade's colour.</small></label>
      <label data-cfgstrat="brkscalp">Breakout Scalper — probability % step <input id="cfg_BRKSCALP_PROB_PERC" type="number" step="0.1" min="0.01" max="10">
        <small class="cfgdesc">DI + Breakout Scalper only: the % step for the probability meter on the strategy timeframe. 1.0 = default (matches the indicator). N (max legs) comes from the global Basket legs knob.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — timeframe <select id="cfg_TPB_TF"><option value="M1">M1</option><option value="M3">M3 (validated)</option><option value="M5">M5</option><option value="M15">M15</option></select>
        <small class="cfgdesc">Trend Pullback only: the chart timeframe for the EMA20/50 cross + pullback. M3 = the validated EURUSD config. Changing it needs a RESTART.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — fast EMA <input id="cfg_TPB_EMA_FAST" type="number" step="1" min="2" max="200">
        <small class="cfgdesc">Trend Pullback only: fast EMA period — the line price must pull back and TOUCH to trigger entry. 20 = default.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — slow EMA <input id="cfg_TPB_EMA_SLOW" type="number" step="1" min="3" max="400">
        <small class="cfgdesc">Trend Pullback only: slow EMA period — the fast EMA crossing it ARMS the direction (cross up = longs only, down = shorts only). 50 = default.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — pullback window (candles) <input id="cfg_TPB_WINDOW" type="number" step="1" min="1" max="300">
        <small class="cfgdesc">Trend Pullback only: how many candles AFTER a cross to wait for the pullback touch. No touch within the window = no trade this cross. 30 = default.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — stop (pips) <input id="cfg_TPB_STOP_PIPS" type="number" step="0.5" min="0.1" max="100000">
        <small class="cfgdesc">Trend Pullback only: stop distance in PIPS. 15 = validated on EURUSD. Pip SIZE is set below (pip value) so this works on any symbol.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — pip value (price) <input id="cfg_TPB_PIP" type="number" step="0.00001" min="0.00001" max="100">
        <small class="cfgdesc">Trend Pullback only: the price move of ONE pip for the traded symbol. EURUSD = 0.0001 (default); gold = 0.10. Stop distance in price = stop-pips × this.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — reward:risk <input id="cfg_TPB_RR" type="number" step="0.5" min="0.2" max="20">
        <small class="cfgdesc">Trend Pullback only: target = stop × this. 2.0 = 1:2 (validated). 3.0 = 1:3. No breakeven, no trailing — stop & target are fixed at entry.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — ADX filter <select id="cfg_TPB_USE_ADX"><option value="true">ON (ADX &gt;= min)</option><option value="false">OFF</option></select>
        <small class="cfgdesc">Trend Pullback only: require ADX(14) &gt;= the minimum below at entry — the trend-strength gate that passed walk-forward on EURUSD. ON = default.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — ADX min <input id="cfg_TPB_ADX_MIN" type="number" step="1" min="0" max="100">
        <small class="cfgdesc">Trend Pullback only: the ADX threshold when the ADX filter is ON. 25 = validated. Lower = more trades (weaker trends); higher = fewer, stronger.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — session start (UTC hr) <input id="cfg_TPB_HOUR_LO" type="number" step="1" min="0" max="24">
        <small class="cfgdesc">Trend Pullback only: only take entries at/after this UTC hour. 0 with the end = 24 means ALL hours. 8am-2pm PKT = start 3, end 9.</small></label>
      <label data-cfgstrat="trend_pullback">Trend Pullback — session end (UTC hr) <input id="cfg_TPB_HOUR_HI" type="number" step="1" min="0" max="24">
        <small class="cfgdesc">Trend Pullback only: only take entries BEFORE this UTC hour (exclusive). Leave start 0 / end 24 for all hours. 8am-2pm PKT = 3..9.</small></label>
      <label data-cfgstrat="supertrend_ai_v3">ST-AI v3 — min signal strength <input id="cfg_STAIV3_STR_MIN" type="number" step="1" min="0" max="10">
        <small class="cfgdesc">v3 only: only OPEN when the ST-AI signal strength (0–9, the number on each chart arrow) is &gt;= this. 0 = take every flip. The KEY filter — strong signals only, skip the chop whipsaws. Validated: 4.</small></label>
      <label data-cfgstrat="supertrend_ai_v3">ST-AI v3 — ratchet lock: ARM ($) <input id="cfg_STAIV3_ARM" type="number" step="0.5" min="0" max="1000">
        <small class="cfgdesc">v3 only: the milestone lock ARMS once floating profit peaks past this many $. 0 = off (ride to the opposite flip with no profit lock). Validated: 4.</small></label>
      <label data-cfgstrat="supertrend_ai_v3">ST-AI v3 — ratchet lock: GIVE-BACK ($) <input id="cfg_STAIV3_GIVEBACK" type="number" step="0.5" min="0" max="1000">
        <small class="cfgdesc">v3 only: once armed, CLOSE when profit gives back this many $ from its peak (the floor only ratchets UP, so a deep winner never round-trips to break-even). GIVE-BACK = ARM reproduces the milestone ladder. In CHANDELIER mode this is the trail distance. Validated: 4.</small></label>
      <label data-cfgstrat="supertrend_ai_v3">ST-AI v3 — lock mode <select id="cfg_STAIV3_LOCK_FROM_ENTRY"><option value="false">RATCHET (arm after +$ARM peak)</option><option value="true">CHANDELIER (trail from entry)</option></select>
        <small class="cfgdesc">v3 only: RATCHET = the give-back trail only starts once profit peaks past $ARM (below that, ride to stop/flip). CHANDELIER = the GIVE-BACK trail is live FROM ENTRY (ignores ARM) — also cuts a loser at ~ -$GIVEBACK. Backtest: chandelier has higher PF + half the drawdown, but a tighter / more slippage-sensitive exit. Forward-test vs ratchet before trusting. Default: RATCHET.</small></label>
      <label data-cfgstrat="supertrend_ai_v3">ST-AI v3 — hard stop ($, negative) <input id="cfg_STAIV3_HARD_STOP" type="number" step="0.5" max="0">
        <small class="cfgdesc">v3 only: catastrophe stop in $ (negative, e.g. -8) for when price runs against the entry before the laggy line flips. 0 = off. Mandatory on a ride. Validated: -8.</small></label>
      <label data-cfgstrat="supertrend_ai_v3">ST-AI v3 — strength-3 tier <select id="cfg_STAIV3_TIER3_ENABLED"><option value="false">OFF (strong signals only)</option><option value="true">ON (also take weak tier)</option></select>
        <small class="cfgdesc">v3 only: when ON, ALSO open on the weaker strength-3 flips (below the main min-strength), but ride them on a TIGHTER grab-and-run lock set below. Backtest: a small help on practice data but a slight DRAG on the real feed — NOT proven. Forward-test on demo. Default: OFF.</small></label>
      <label data-cfgstrat="supertrend_ai_v3">ST-AI v3 — strength-3 tier: min strength <input id="cfg_STAIV3_TIER3_STR_MIN" type="number" step="1" min="0" max="10">
        <small class="cfgdesc">v3, tier ON only: also take flips with strength &gt;= this and below the main min-strength. Default: 3 (so with main=4 it adds exactly strength-3 flips).</small></label>
      <label data-cfgstrat="supertrend_ai_v3">ST-AI v3 — strength-3 tier: lock ARM ($) <input id="cfg_STAIV3_TIER3_ARM" type="number" step="0.5" min="0" max="1000">
        <small class="cfgdesc">v3, tier ON only: the ratchet ARM ($) for weak-tier (strength-3) trades — tighter than the strong-tier arm so you grab-and-run. Default: 2.</small></label>
      <label data-cfgstrat="supertrend_ai_v3">ST-AI v3 — strength-3 tier: lock GIVE-BACK ($) <input id="cfg_STAIV3_TIER3_GIVEBACK" type="number" step="0.5" min="0" max="1000">
        <small class="cfgdesc">v3, tier ON only: the ratchet GIVE-BACK ($) for weak-tier (strength-3) trades. The hard stop is shared with the strong tier. Default: 2.</small></label>
      <label>Near-tick loop <select id="cfg_FAST_LOOP_ENABLED"><option value="false">OFF (normal 1s loop)</option><option value="true">ON (fast / near-tick)</option></select>
        <small class="cfgdesc">GLOBAL, OFF by default. ON = the engine loop runs much faster (see interval below) so exits/opens react closer to per-tick — useful for M1 scalping. Isolated: it only shortens the loop sleep, no strategy logic changes. Leave OFF unless running a fast scalper.</small></label>
      <label>Near-tick interval (s) <input id="cfg_FAST_LOOP_SECONDS" type="number" step="0.01" min="0.02" max="1">
        <small class="cfgdesc">Loop interval (seconds) when Near-tick loop is ON. 0.1 = poll ~10×/sec (≈ per-tick on gold). Lower = faster/more CPU. Ignored when Near-tick loop is OFF.</small></label>
      <label>Order mode <select id="cfg_DRY_RUN"><option value="false">LIVE ORDERS</option><option value="true">DRY-RUN (no orders)</option></select>
        <small class="cfgdesc">LIVE places real demo orders. DRY-RUN logs every decision but sends no orders — safe for watching.</small></label>
    </div>
    <div style="display:flex;gap:10px;margin-top:14px;flex-wrap:wrap;align-items:center">
      <button class="fbtn" style="border-color:var(--green);color:var(--green)" onclick="saveConfig()">💾 Save settings</button>
      <button class="fbtn" id="cfgRestart" style="display:none;border-color:var(--amber);color:var(--amber)" onclick="restartEngine()">↻ Restart engine to apply</button>
      <span id="cfgmsg" class="m"></span>
    </div>
    <div class="m" style="font-size:11px;margin-top:10px;line-height:1.5">
      Lot / trailing / order-mode apply on the next loop. Strategy, symbol and timeframe need a restart to take effect. The basket stop is set in the stop control above.
      Note: some strategies (Trend Ride, hedges, pip-scalp) use their OWN built-in targets/stops and ignore the grid/target/stop values here.
    </div>
  </div>
</div>

<div class="full">
  <div class="panel" id="btpanel">
    <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:12px">
      <h2 style="margin:0">Backtest</h2>
      <span class="m" style="font-size:11px">replays a strategy over MT5 history — works on weekends</span>
    </div>
    <div class="cfggrid">
      <label>Strategy<select id="bt_strategy"></select>
        <small class="cfgdesc">Which strategy to replay. (pullback_scalp isn't supported.)</small></label>
      <label>Symbol<input id="bt_symbol" type="text" value="XAUUSD">
        <small class="cfgdesc">Instrument to pull history for, e.g. XAUUSD.</small></label>
      <label>Timeframe<select id="bt_timeframe" onchange="updateBtHints()"><option>M1</option><option>M5</option><option>M15</option></select>
        <small class="cfgdesc">Candle size. M1 = finer/slower, M5 = faster/coarser.</small></label>
      <label>Bars<input id="bt_bars" type="number" value="5000" step="500" min="200" oninput="updateBtHints()">
        <small class="cfgdesc">How many recent candles — the time span depends on the timeframe. On M5: 288 ≈ 1 day, 1440 ≈ 1 week, 6000 ≈ 1 month, 20000 ≈ 3.3 months. On M1 it's 5× shorter (1440 ≈ 1 day). Use ≥ a few thousand for a meaningful result.</small></label>
      <label>Spread (price)<input id="bt_spread" type="number" step="0.01" placeholder="auto (live)">
        <small class="cfgdesc">Cost per trade. Blank = use the symbol's current live spread.</small></label>
      <label>Commission ($/0.01 lot)<input id="bt_commission" type="number" step="0.01" value="0">
        <small class="cfgdesc">Round-trip commission per 0.01 lot. 0 for spread-only accounts.</small></label>
    </div>
    <div style="margin:16px 0 6px;display:flex;align-items:center;gap:8px;flex-wrap:wrap">
      <b style="font-size:13px">Strategy overrides</b>
      <span class="m" style="font-size:11px">— tune knobs for THIS run only; blank = the strategy's own default. Ignored if the strategy doesn't have that knob. Never touches live config.</span>
    </div>
    <div class="cfggrid">
      <label>Trend MA period (candles)<input id="ov_trend_ma_period" type="number" step="1" min="2" placeholder="default">
        <small class="cfgdesc">Trend length in candles. On M5: 20 ≈ 100min (tuned), 12 = 1h, 6 = 30m.</small></label>
      <label>Trend EMA period (candles)<input id="ov_trend_ema_period" type="number" step="1" min="2" placeholder="default">
        <small class="cfgdesc">EMA200 Trend strategy: EMA length in candles. On M1, 200 ≈ 3.3h.</small></label>
      <label>Re-entry pullback ($)<input id="ov_reentry_pullback" type="number" step="0.5" min="0" placeholder="default">
        <small class="cfgdesc">EMA200 Trend: $ pullback before re-opening the same side. "off"/0 = immediate. Tuned ≈ $8.</small></label>
      <label>Trail arm ($)<input id="ov_trail_start" type="number" step="0.5" placeholder="default">
        <small class="cfgdesc">Trend Ride / v13: profit level that arms the trailing lock. "off" = no trail.</small></label>
      <label>Trail give-back ($)<input id="ov_trail_giveback" type="number" step="0.1" placeholder="default">
        <small class="cfgdesc">Close once profit falls this much from its peak after arming.</small></label>
      <label>Spike filter (× avg range)<input id="ov_max_entry_range_ratio" type="number" step="0.1" placeholder="default">
        <small class="cfgdesc">Trend Ride: skip entry when the candle is this × the average range. "off" = no filter.</small></label>
      <label>Min ER (trend quality)<input id="ov_min_er" type="number" step="0.05" placeholder="default">
        <small class="cfgdesc">Trend Ride: only enter when Efficiency Ratio ≥ this (0..1). Higher = only cleaner trends. "off"/0 = no filter. Tuned 0.20.</small></label>
      <label>ER period (bars)<input id="ov_er_period" type="number" step="1" min="2" placeholder="default">
        <small class="cfgdesc">Trend Ride: lookback for the Efficiency Ratio. Tuned 20.</small></label>
      <label>Grid step ($)<input id="ov_grid_step" type="number" step="0.5" placeholder="default">
        <small class="cfgdesc">Grid strategies: price move that adds the next trade.</small></label>
      <label>Lot step (+/level)<input id="ov_lot_step" type="number" step="0.01" min="0" placeholder="default">
        <small class="cfgdesc">Grid strategies: +lot per deeper level (0 = flat, 0.01 = 0.01,0.02,0.03…). Averaging down — test vs flat.</small></label>
      <label>Max trades<input id="ov_max_trades" type="number" step="1" min="1" placeholder="default">
        <small class="cfgdesc">Grid strategies: cap on trades per basket.</small></label>
      <label>Basket stop ($, negative)<input id="ov_basket_stop" type="number" step="1" placeholder="default">
        <small class="cfgdesc">Grid / v13: basket loss that force-closes. Must be negative.</small></label>
    </div>
    <div style="display:flex;gap:10px;margin-top:14px;flex-wrap:wrap;align-items:center">
      <button class="fbtn" style="border-color:var(--blue);color:var(--blue)" onclick="runBacktest()">▶ Run backtest</button>
      <span id="btmsg" class="m"></span>
    </div>
    <div id="btmeta" class="m" style="font-size:11px;margin-top:10px"></div>
    <div class="btstat" id="btstats" style="display:none"></div>
    <div id="btexits" class="m" style="font-size:11px;margin-top:8px"></div>
    <div class="m" style="font-size:11px;margin-top:10px;line-height:1.5">
      ⚠ Backtests are approximate and tend to be optimistic vs live: decisions are checked once per bar (not every tick), fills are perfect, spread is fixed and there's no slippage. Treat the result as a ceiling, and prefer running it while the engine is stopped.
    </div>
  </div>
</div>

<div id="log"></div>

<div class="full">
  <div class="panel">
    <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:10px">
      <h2 style="margin:0">Performance <span id="rangelabel" style="color:var(--muted)">(all time)</span></h2>
      <div class="filters">
        <select id="symPick" onchange="pickSym(this.value)" title="Filter by symbol"></select>
        <select id="stratPick" onchange="pickStrat(this.value)" title="Filter by strategy"></select>
        <span style="width:1px;height:20px;background:var(--line)"></span>
        <button class="fbtn" data-range="all" onclick="setRange('all',this)">All</button>
        <button class="fbtn active" data-range="today" onclick="setRange('today',this)">Today</button>
        <button class="fbtn" data-range="yesterday" onclick="setRange('yesterday',this)">Yesterday</button>
        <select id="dayPick" onchange="pickDay(this.value)">
          <option value="">Pick a day…</option>
        </select>
        <span style="width:1px;height:20px;background:var(--line)"></span>
        <button class="fbtn" style="border-color:var(--red);color:var(--red)" onclick="clearData()"
          title="Delete this instance's stored trade history and reset the daily P&amp;L so you can monitor fresh. A backup is saved first; any OPEN trade is left untouched.">🗑 Clear all data</button>
      </div>
    </div>
    <div class="perf">
      <div class="ringwrap">
        <div class="ring" id="ring-win"><div class="hole">
          <div><b id="winpct">0%</b><br><small>win rate</small></div></div></div>
        <span id="winsub">0 / 0</span>
      </div>
      <div class="ringwrap">
        <div class="ring" id="ring-profit" style="--c:#3fb950"><div class="hole">
          <div><b id="gprofit" class="win">$0</b><br><small>profit</small></div></div></div>
        <span>gross profit</span>
      </div>
      <div class="ringwrap">
        <div class="ring" id="ring-loss" style="--c:#f85149"><div class="hole">
          <div><b id="gloss" class="loss">$0</b><br><small>loss</small></div></div></div>
        <span>gross loss</span>
      </div>
      <div>
        <div class="kv"><span>Net P&L</span><b id="netpnl" class="big">$0.00</b></div>
        <div class="kv"><span>Baskets closed</span><b id="tcount">0</b></div>
        <div class="kv"><span>Avg / basket</span><b id="tavg">$0.00</b></div>
        <div class="kv"><span>Best / Worst</span><b id="tbw">$0 / $0</b></div>
        <div class="kv"><span>Profit factor</span><b id="tpf">—</b></div>
        <svg id="chart" viewBox="0 0 600 120" preserveAspectRatio="none"></svg>
        <div style="color:var(--muted);font-size:11px">cumulative net P&L over baskets</div>
      </div>
    </div>
  </div>

  <div class="panel">
    <h2>Trades (each closed basket)</h2>
    <div class="tbl-scroll">
      <table><thead><tr>
        <th>#</th><th>Closed (PKT)</th><th>Side</th><th>Orders</th>
        <th>Duration</th><th>Reason</th><th title="worst the basket floated against you (max adverse excursion)">Worst</th><th>P&L</th>
      </tr></thead><tbody id="trows">
        <tr><td colspan="8" class="empty">No baskets closed yet.</td></tr>
      </tbody></table>
    </div>
  </div>
</div>

<script>
async function act(what){
  await fetch('/api/'+what, {method:'POST'});
  refresh();
}
function killIt(){
  if(confirm('Stop the bot and CLOSE ALL open trades now?')) act('stop');
}
async function clearData(){
  if(!confirm('Clear ALL stored trade data and P&L for this instance? The trade history is deleted and the daily P&L resets so you can monitor fresh. A backup is saved first, and any OPEN trade is left untouched.')) return;
  let j={}; try{ j=await (await fetch('/api/clear_data',{method:'POST'})).json(); }catch(e){}
  if(j && j.ok===false){ alert('Not cleared: '+(j.msg||'error')); return; }
  curRange='today';
  document.querySelectorAll('.filters [data-range]').forEach(b=>b.classList.toggle('active', b.dataset.range==='today'));
  refresh(); refreshTrades();
}
async function post(path){
  const r = await fetch(path, {method:'POST'});
  let j={}; try{ j=await r.json(); }catch(e){}
  if(j && j.ok===false && j.msg) alert('Not applied: '+j.msg);
  refresh();
}
function setTrend(mode){ post('/api/trend/'+mode); }
function applyRange(){
  const lo=document.getElementById('rlow').value, hi=document.getElementById('rhigh').value;
  if(lo===''||hi===''){ alert('Enter both low and high.'); return; }
  post('/api/range?low='+encodeURIComponent(lo)+'&high='+encodeURIComponent(hi));
}
function clearRange(){ post('/api/range/clear'); }
function armKill(){
  const v=document.getElementById('killpx').value;
  if(v===''){ alert('Enter a price for the kill switch.'); return; }
  post('/api/kill_price?price='+encodeURIComponent(v));
}
function clearKill(){ post('/api/kill_price/clear'); }
function manualOrder(side){
  if(confirm('Open a '+side.toUpperCase()+' order now on the current strategy?'))
    post('/api/order/'+side);
}
function closeBasket(){
  post('/api/close');            // immediate, no confirmation
}
// Arm ONE manual recovery burst. This routes THROUGH the strategy (/api/recovery):
// the burst opens only while a basket is parked, is gated by the entry guards
// (support/room + RSI), and is capped at the strategy's hard leg limit — so clicking
// can no longer pile a basket up past the cap. One click = one guarded burst.
function addRecoveryLeg(){
  post('/api/recovery');
}
function pauseToggle(){ post('/api/pause/toggle'); }
let rangeFocused=false;   // don't overwrite the inputs while the user types
['rlow','rhigh'].forEach(id=>{
  document.addEventListener('focusin', e=>{ if(e.target.id===id) rangeFocused=true; });
  document.addEventListener('focusout', e=>{ if(e.target.id===id) rangeFocused=false; });
});
let killFocused=false;    // don't overwrite the kill input while the user types
document.addEventListener('focusin',  e=>{ if(e.target.id==='killpx') killFocused=true; });
document.addEventListener('focusout', e=>{ if(e.target.id==='killpx') killFocused=false; });
function updateManual(st){
  const running = !!st.running;
  // While STOPPED, reflect the STAGED values on the controls (they apply on START).
  if(!running && st.pending){
    const pg = st.pending;
    st.trend_override = pg.trend_override;
    st.price_range = pg.price_range;
    st.paused = pg.paused;
    st.kill_price = pg.kill_price;
    if(pg.basket_stop){
      st.basket_stop_mode = pg.basket_stop.mode;
      const v = pg.basket_stop.value;
      if(v!=='' && v!=null){
        if(pg.basket_stop.mode==='price') st.basket_stop_price = Number(v);
        else st.basket_stop = Number(v);
      }
    }
  }
  // Config controls (trend / price range / basket stop / kill) stay usable while STOPPED
  // and are staged, applying on START. Only "Order now" (live buy/sell/close) needs the
  // running engine, so disable just that row when stopped.
  document.getElementById('manual').className = 'panel';
  document.getElementById('orderrow').className = 'mrow' + (running ? '' : ' disabled');
  document.getElementById('mstate').textContent = running ? '' : '(set these now — they apply when you START; live orders need the engine running)';
  const ov = st.trend_override || null;   // null = auto
  document.getElementById('tr-auto').className = 'fbtn' + (ov===null?' active':'');
  document.getElementById('tr-buy').className  = 'fbtn' + (ov==='BUY'?' active':'');
  document.getElementById('tr-sell').className = 'fbtn' + (ov==='SELL'?' active':'');
  document.getElementById('trendcur').textContent =
     'current: ' + (ov ? ('MANUAL '+ov) : 'auto');
  const pr = st.price_range || null;
  document.getElementById('rangecur').textContent =
     pr ? ('active: '+pr[0]+' – '+pr[1]) : 'auto (no range)';
  if(!rangeFocused && pr){
    document.getElementById('rlow').value = pr[0];
    document.getElementById('rhigh').value = pr[1];
  }
  const paused = !!st.paused;
  const pb = document.getElementById('mpause');
  pb.textContent = paused ? '▶ RESUME' : '⏸ PAUSE';
  pb.className = 'fbtn' + (paused ? ' active' : '');
  pb.style.borderColor = paused ? 'var(--green)' : 'var(--amber)';
  pb.style.color = paused ? 'var(--green)' : 'var(--amber)';
  document.getElementById('pausecur').textContent =
     paused ? 'PAUSED — no new orders (open basket still managed)'
            : 'manual orders ignore the price range';
  // ---- kill switch (price): armed status + keep the input in sync ----
  const kc = document.getElementById('killcur');
  if(st.kill_price!=null){
    const way = (st.kill_side==='below') ? 'falls to ' : (st.kill_side==='above' ? 'rises to ' : 'reaches ');
    kc.innerHTML = '<span style="color:var(--red);font-weight:700">● ARMED: STOP ALL if price '
      +way+Number(st.kill_price).toFixed(2)+'</span>';
    if(!killFocused) document.getElementById('killpx').value = st.kill_price;
  } else {
    kc.textContent = 'stops the bot & closes everything when price hits the level';
  }
  // ---- basket stop: status + radio mode selector (pre-checked to the applied mode) ----
  const def = (st.basket_stop_default!==null && st.basket_stop_default!==undefined)
                ? '$'+Number(st.basket_stop_default).toFixed(0) : 'config';
  const mode = st.basket_stop_mode || 'default';
  const bc = document.getElementById('bscur');
  if(mode==='off'){
    bc.innerHTML = '<span style="color:var(--red);font-weight:700">● CURRENT: OFF — no safety stop (blow-up risk)</span> <span class=m>· default '+def+'</span>';
  } else if(mode==='price'){
    const armed = st.basket_stop_price_armed;
    const warn = (armed===false) ? ' <span style="color:var(--red)">⚠ level is on the WINNING side — won\\'t trigger</span>' : '';
    bc.innerHTML = '<span style="color:var(--blue);font-weight:700">● CURRENT: PRICE stop @ '+Number(st.basket_stop_price).toFixed(2)+'</span>'+warn+' <span class=m>· $ stop disabled · default '+def+'</span>';
  } else if(mode==='dollar'){
    bc.innerHTML = '<span style="color:var(--amber);font-weight:700">● CURRENT: $'+Number(st.basket_stop).toFixed(2)+' (custom $)</span> <span class=m>· default '+def+'</span>';
  } else {
    const cur = (st.basket_stop!==null && st.basket_stop!==undefined) ? '$'+Number(st.basket_stop).toFixed(2) : def;
    bc.innerHTML = '<span style="color:var(--green);font-weight:700">● CURRENT: '+cur+' (default $ stop)</span>';
  }
  // pre-check the applied category's radio (hard covers default/dollar/off; price
  // is its own), render its options — until the user picks one.
  const radioMode = (mode==='price') ? 'price' : 'hard';
  if((!bsTouchedI && radioMode!==curBsModeI) || curBsModeI===null){
    const rb=document.querySelector('input[name=bsmode][value="'+radioMode+'"]');
    if(rb){ rb.checked=true; curBsModeI=radioMode; renderBsI(radioMode); }
  }
  const hint=document.getElementById('bspricehint');
  if(hint){ const b=(st.bid!=null)?Number(st.bid).toFixed(2):'?';
    hint.textContent='now '+b+' · BUY basket → set BELOW · SELL basket → set ABOVE'; }
}
let bsTouchedI=false, curBsModeI=null;
function bsSelI(){ const r=document.querySelector('input[name=bsmode]:checked'); return r?r.value:'hard'; }
function bsModeSel(){ bsTouchedI=true; curBsModeI=bsSelI(); renderBsI(curBsModeI); }
function renderBsI(mode){           // mode = 'hard' | 'price'
  const el=document.getElementById('bsopts');
  if(mode==='price'){
    el.innerHTML='<span class="mlabel"></span><input class="minp" id="bsprice" type="number" step="0.01" placeholder="e.g. 4100" onfocus="bsTouchedI=true"> <span class="m">price →</span> <button class="fbtn" onclick="applyBsI(\\'price\\')">Set (live)</button> <span id="bspricehint" class="m"></span>';
  } else {
    el.innerHTML='<span class="mlabel"></span><input class="minp" id="bsval" type="number" step="1" max="0" placeholder="e.g. -40" onfocus="bsTouchedI=true"> <span class="m">$ loss →</span> <button class="fbtn" onclick="applyBsI(\\'dollar\\')">Set (live)</button> <button class="fbtn" onclick="applyBsI(\\'default\\')">Default</button> <button class="fbtn" style="border-color:var(--red);color:var(--red)" onclick="applyBsI(\\'off\\')">✕ Remove (off)</button>';
  }
}
async function applyBsI(mode){      // mode = dollar | price | default | off
  let value='';
  if(mode==='dollar'){ value=(document.getElementById('bsval')||{}).value||'';
    if(value===''){ alert('Enter a $ loss amount, e.g. -40'); return; } }
  else if(mode==='price'){ value=(document.getElementById('bsprice')||{}).value||'';
    if(value===''){ alert('Enter a price level, e.g. 4100'); return; } }
  else if(mode==='off'){ if(!confirm('Remove the basket stop? With NO stop a single runaway basket can wipe the account. Demo only — proceed?')) return; }
  const r = await (await fetch('/api/basket_stop',{method:'POST',body:new URLSearchParams({mode, value})})).json();
  if(!r.ok){ alert(r.msg||'failed'); return; }
  refresh();
}
const CFG_KEYS=['STRATEGY','SYMBOL','TIMEFRAME','LOT','BASKET_TRAIL_ENABLED',
  'BASKET_TRAIL_ARM','BASKET_TRAIL_GIVEBACK','BASKET_TRAIL_FLOOR',
  'DAILY_PROFIT_TARGET','DAILY_LOSS_LIMIT','RANGE_BURST','BASKET_BURST','BASKET_PROFIT_TARGET','BASKET_STOP_LOSS','TREND_RIDER_STOP','RECENT_RANGE_BURST','ELDER_INTRABAR','ELDER_THU_FRI_ONLY','ELDER_K','ELDER_LEN','ELDER_ARM','ELDER_GIVE','ELDER_HTF_FILTER','ELDER_SLOPE_MIN','ELDER_SESS_START','ELDER_SESS_END','AICHAN_LEN','AICHAN_K','AICHAN_NRTR','AICHAN_NRTR_MULT','CHOP_AICHAN','CHOP_ELDER','CHOP_MAMBA','CHOP_PULLBACK_SLOW','CHOP_RWI_MIN','CHOP_TQC_MIN','ADX_FILTER_ENABLED','STAI_FLIP_EXIT','STAI_STRENGTH_MIN','MG_PROGRESSION','MG_GRID_STEP','MG_MAX_LEGS','MG_BASE_PROFIT','MG_BASKET_STOP','MG_DI_FILTER','MG_DI_THRESH','EB_BASE_LEGS','EB_LEG_STEP','EB_LOT_MULT','EB_BASE_PROFIT','EB_MAX_LEGS','EB_MAX_LOT','EB_BASKET_STOP','EB_RESET_ON_LOSS','EB_GUARD_MOVE','MA200R_TF','MA200R_MA_PERIOD','MA200R_RETEST_LOOK','MA200R_RETEST_ATR','MA200R_STOP_ATR','MA200R_ATR_PERIOD','MA200R_DI_PERIOD','MA200R_DI_GAP','DISCALP_TF','DISCALP_DI_PERIOD','DISCALP_ADX_MIN','DISCALP_SLOPE_BARS','DISCROSS_TF','DISCROSS_DI_PERIOD','DISCROSS_USE_ADX','DISCROSS_ADX_MIN','DISCROSS_TURN_FLIP','DISCROSS_TURN_BARS','DISCROSS_CONFIRM_CONVERGE','DISCROSS_CAUTION_TRIM','DISCROSS_CAUTION_LEGS','DISCROSS_FLIP_COOLDOWN','DISCROSS_FLAT_ON_TURN','DISCROSS_REOPEN_COOLDOWN','DIFLAT_TF','DIFLAT_DI_PERIOD','DIFLAT_TURN_BARS','DIFLAT_REOPEN_COOLDOWN','DIFLAT_USE_ADX','DIFLAT_ADX_MIN','DIFLAT_MAX_PER_RUN','DIREC_START_HOUR','DIREC_FLAT_HOUR','MAMBA_EXIT_MODE','MAMBA_RR','MAMBA_K','MAMBA_STOP_ATR','MAMBA_START_HOUR','MAMBA_FLAT_HOUR','GRIDH_LOT_START','GRIDH_LOT_MULT','GRIDH_TP_PIPS','GRIDH_STEP_PIPS','GRIDH_MAX_ORDERS','GRIDH_PIP_VALUE','GRIDH_SPAM','GRIDH_PER_LEG_TP','GRIDH_BASKET_STOP','GRIDH_START_HOUR','GRIDH_FLAT_HOUR','GRIDH_DIR_MODE','GRIDH_SIGNAL_TF','GRIDH_EMA_PERIOD','GRIDH_SWING_STRENGTH','STAIV2_SIGNAL_MODE','STAIV2_STRUCTURE','STAIV2_REQUIRE_STEP','STAIV2_DI_FILTER','STAIV2_DI_TF','STAIV2_DI_PERIOD','STAIV2_MAX_LEGS','STAIV2_FLAT_REVERSION','STAIV2_DI_CONVERGE_GAP','STAIV2_START_HOUR','STAIV2_FLAT_HOUR','BRKSCALP_TP','BRKSCALP_LOSS_MODE','BRKSCALP_STOP','BRKSCALP_DI_PERIOD','BRKSCALP_SLOPE_BARS','BRKSCALP_CONVERGE_GAP','BRKSCALP_PROB_MIN','BRKSCALP_PROB_PERC','BRKSCALP_BE_ARM','BRKSCALP_BE_LEVEL','BRKSCALP_ADD_GATE','BRKSCALP_BIDIR','TPB_TF','TPB_EMA_FAST','TPB_EMA_SLOW','TPB_WINDOW','TPB_STOP_PIPS','TPB_PIP','TPB_RR','TPB_USE_ADX','TPB_ADX_MIN','TPB_HOUR_LO','TPB_HOUR_HI','STAIV3_STR_MIN','STAIV3_ARM','STAIV3_GIVEBACK','STAIV3_LOCK_FROM_ENTRY','STAIV3_HARD_STOP','STAIV3_TIER3_ENABLED','STAIV3_TIER3_STR_MIN','STAIV3_TIER3_ARM','STAIV3_TIER3_GIVEBACK','FAST_LOOP_ENABLED','FAST_LOOP_SECONDS','DRY_RUN'];
const CFG_BOOL=['DRY_RUN','BASKET_TRAIL_ENABLED','ADX_FILTER_ENABLED','AICHAN_NRTR','CHOP_AICHAN','CHOP_ELDER','CHOP_MAMBA','CHOP_PULLBACK_SLOW','STAI_FLIP_EXIT','EB_RESET_ON_LOSS','MA200R_DI_GAP','MG_DI_FILTER','DISCROSS_USE_ADX','DISCROSS_TURN_FLIP','DISCROSS_CONFIRM_CONVERGE','DISCROSS_CAUTION_TRIM','DISCROSS_FLAT_ON_TURN','DIFLAT_USE_ADX','GRIDH_SPAM','GRIDH_PER_LEG_TP','STAIV2_REQUIRE_STEP','STAIV2_DI_FILTER','BRKSCALP_BIDIR','TPB_USE_ADX','STAIV3_LOCK_FROM_ENTRY','STAIV3_TIER3_ENABLED','ELDER_INTRABAR','ELDER_THU_FRI_ONLY','ELDER_HTF_FILTER','FAST_LOOP_ENABLED'];
let STRAT_FILTERS={};   // key -> ["ADX(14)≥30 on M5", ...]
function toggleTrail(){
  const on=document.getElementById('cfg_BASKET_TRAIL_ENABLED').value==='true';
  document.getElementById('trailfields').style.display = on ? 'contents' : 'none';
}
function toggleConfig(){
  const p=document.getElementById('cfgpanel');
  p.classList.toggle('open');
  if(p.classList.contains('open')){ loadConfig(); p.scrollIntoView({behavior:'smooth'}); }
}
let STRAT_INFO={};   // key -> {name, description, def_burst, def_target}
let CUR_SETTINGS={};  // last-loaded editable settings (key -> {value, needs_restart})
function esc(x){ return (x||'').replace(/&/g,'&amp;').replace(/</g,'&lt;'); }
function showStratDesc(){
  const sel=document.getElementById('cfg_STRATEGY');
  const info=STRAT_INFO[sel.value];
  const fl=(STRAT_FILTERS[sel.value]||[]);
  const adxOn=(document.getElementById('cfg_ADX_FILTER_ENABLED')||{}).value!=='false';
  let badge='';
  if(fl.length){
    const txt='Filters: '+fl.join(', ')+(adxOn?'':' (currently OFF fleet-wide)');
    badge=' <span style="font-size:11px;padding:1px 6px;border-radius:4px;border:1px solid '
      +(adxOn?'var(--green);color:var(--green)':'var(--muted,#888);color:var(--muted,#888)')
      +'">'+esc(txt)+'</span>';
  } else {
    badge=' <span style="font-size:11px;color:var(--muted,#888)">No entry filters</span>';
  }
  document.getElementById('cfgStratDesc').innerHTML =
    info ? '<b>'+esc(info.name)+'</b>'+badge+' — '+esc(info.description) : 'Select a strategy to see what it does.';
  // Strategy-scoped knobs: a field tagged data-cfgstrat="k1 k2" shows ONLY when one
  // of those strategies is selected (it is ignored by every other strategy). Fields
  // with no data-cfgstrat are global and always shown.
  document.querySelectorAll('[data-cfgstrat]').forEach(el=>{
    const keys=(el.getAttribute('data-cfgstrat')||'').split(' ').filter(Boolean);
    const show = keys.includes(sel.value);
    el.style.display = show ? '' : 'none';
  });
  refreshCfgMore();   // show the "more" toggle only where a now-visible desc overflows
  // Pre-fill the universal override fields with the EFFECTIVE value for this strategy:
  // the override if one is set (>0), else the strategy's OWN default — so you always
  // see what is actually in effect (e.g. $2 for Grid Basket Scalp), not the raw 0.
  const d2=STRAT_INFO[sel.value]||{};
  const be=document.getElementById('cfg_BASKET_BURST');
  if(be){ const ov=CUR_SETTINGS.BASKET_BURST, hasOv=ov&&Number(ov.value)>0;
    be.value = hasOv ? Number(ov.value) : (d2.def_burst!=null ? d2.def_burst : 0); }
  const te=document.getElementById('cfg_BASKET_PROFIT_TARGET');
  if(te){ const ov=CUR_SETTINGS.BASKET_PROFIT_TARGET, hasOv=ov&&Number(ov.value)>0;
    te.value = hasOv ? Number(ov.value) : (d2.def_target!=null ? d2.def_target : 0); }
}
async function loadConfig(){
  let d; try{ d=await (await fetch('/api/config')).json(); }catch(e){ return; }
  STRAT_INFO={}; STRAT_FILTERS={};
  (d.strategies||[]).forEach(s=>{ STRAT_INFO[s.key]={name:s.name,description:s.description,def_burst:s.def_burst,def_target:s.def_target}; STRAT_FILTERS[s.key]=s.filters||[]; });
  const sel=document.getElementById('cfg_STRATEGY');
  sel.innerHTML=(d.strategies||[]).map(s=>{
    const tag=(s.filters&&s.filters.length)?'  ·  '+s.filters.join(', '):'';
    return '<option value="'+s.key+'">'+esc(s.name+tag)+'</option>';
  }).join('');
  const s=d.settings||{}; CUR_SETTINGS=s;
  for(const k of CFG_KEYS){
    const el=document.getElementById('cfg_'+k); if(!el||!s[k]) continue;
    el.value = CFG_BOOL.includes(k) ? (s[k].value?'true':'false') : s[k].value;
  }
  showStratDesc();   // reflect the current strategy (also pre-fills effective burst/target)
  updateCfgHints();  // make the candle→time hints match the loaded timeframe
  toggleTrail();     // show/hide the trail sub-fields to match the switch
  initCfgMore();     // add a collapsible "more" toggle to every long description
}
// Each config field's help text is clamped to 2 lines so the grid cells stay aligned.
// A "more ▾" toggle is added after any description and shown only when it actually
// overflows (and is currently visible for the selected strategy).
function cfgMoreToggle(ev){
  ev.preventDefault(); ev.stopPropagation();   // don't let the click reach the label's input
  const m=ev.currentTarget, d=m.previousElementSibling;
  const open=d.classList.toggle('expanded');
  m.textContent=open?'less ▲':'more ▾';
}
function initCfgMore(){
  document.querySelectorAll('.cfggrid .cfgdesc').forEach(d=>{
    const nx=d.nextElementSibling;
    if(nx && nx.classList && nx.classList.contains('cfgmore')) return;  // already added
    const m=document.createElement('span');
    m.className='cfgmore'; m.textContent='more ▾';
    m.addEventListener('click', cfgMoreToggle);
    d.parentNode.insertBefore(m, d.nextSibling);
  });
  refreshCfgMore();
}
function refreshCfgMore(){
  document.querySelectorAll('.cfggrid .cfgdesc').forEach(d=>{
    const m=d.nextElementSibling;
    if(!m || !m.classList || !m.classList.contains('cfgmore')) return;
    if(d.classList.contains('expanded')){ m.style.display=''; return; }
    const over = d.scrollHeight > d.clientHeight + 1;       // clamped text is taller
    const visible = d.offsetParent !== null;                // not hidden by strategy scope
    m.style.display = (visible && over) ? '' : 'none';
  });
}
window.addEventListener('resize', refreshCfgMore);
async function saveConfig(){
  const body={};
  for(const k of CFG_KEYS){
    const el=document.getElementById('cfg_'+k); if(!el) continue;
    body[k] = CFG_BOOL.includes(k) ? (el.value==='true') : el.value;
  }
  // The two universal override fields are pre-filled with the EFFECTIVE value. If the
  // user leaves one at the selected strategy's OWN default, store 0 (= "use the
  // strategy default") instead of pinning that number as a global override. A blank
  // also means "use default". Any other value becomes the override.
  const _sd=STRAT_INFO[(document.getElementById('cfg_STRATEGY')||{}).value]||{};
  if(body.BASKET_BURST===''||(_sd.def_burst!=null&&Number(body.BASKET_BURST)===Number(_sd.def_burst))) body.BASKET_BURST='0';
  if(body.BASKET_PROFIT_TARGET===''||(_sd.def_target!=null&&Number(body.BASKET_PROFIT_TARGET)===Number(_sd.def_target))) body.BASKET_PROFIT_TARGET='0';
  const msg=document.getElementById('cfgmsg'); msg.style.color='var(--muted)'; msg.textContent='saving…';
  let j; try{ j=await (await fetch('/api/config',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})).json(); }
  catch(e){ msg.textContent='save failed'; return; }
  if(!j.ok){ msg.style.color='var(--red)'; msg.textContent='✗ '+(j.msg||'invalid'); return; }
  const btn=document.getElementById('cfgRestart');
  const keys=(j.restart_keys||[]).join(', ');
  if(j.restarted){
    // Auto-restarted server-side — no manual step needed.
    msg.style.color='var(--green)';
    msg.textContent='✓ saved — engine auto-restarted to apply '+keys+' (open basket was closed)';
    btn.style.display='none';
  } else if(j.restart_error){
    // Auto-restart was attempted but failed — offer the manual button as a fallback.
    msg.style.color='var(--amber)';
    msg.textContent='✓ saved, but auto-restart failed: '+j.restart_error+' — use the button.';
    btn.style.display='inline-block';
  } else if(keys && !j.restart_needed){
    // A restart-only key changed but the engine is stopped: applies on next start.
    msg.style.color='var(--green)';
    msg.textContent='✓ saved — '+keys+' will apply when you start the engine';
    btn.style.display='none';
  } else {
    msg.style.color='var(--green)';
    msg.textContent='✓ saved (applied live)';
    btn.style.display='none';
  }
  refresh();
}
async function restartEngine(){
  if(!confirm('Restart the engine? This closes any open basket, then starts fresh with the new settings.')) return;
  const msg=document.getElementById('cfgmsg'); msg.style.color='var(--muted)'; msg.textContent='restarting…';
  let j; try{ j=await (await fetch('/api/restart',{method:'POST'})).json(); }
  catch(e){ msg.textContent='restart failed'; return; }
  if(j.ok){ msg.style.color='var(--green)'; msg.textContent='✓ engine restarted';
    document.getElementById('cfgRestart').style.display='none'; }
  else { msg.style.color='var(--red)'; msg.textContent='✗ '+(j.msg||'failed'); }
  refresh();
}
// ---- timeframe-aware hint helpers: keep candle→time descriptions honest ----
function _tfMin(tf){ return ({M1:1,M5:5,M15:15})[tf]||5; }
function _r1(x){ return Math.round(x*10)/10; }
function _humMins(m){
  m=Math.round(m);
  if(m<60) return m+'min';
  if(m<1440) return _r1(m/60)+'h';
  return _r1(m/1440)+'d';
}
function _candleTime(n,tf){ return _humMins(n*_tfMin(tf)); }
function _setHint(id,html){ const el=document.getElementById(id); if(!el) return;
  const d=el.parentElement.querySelector('.cfgdesc'); if(d) d.innerHTML=html; }
function _barsSpan(bars,tf){
  const d=bars/(1440/_tfMin(tf));               // 24h trading days
  if(d<1) return _r1(d*24)+'h';
  if(d<10) return _r1(d)+' trading days';
  const wk=d/5;                                  // ~5 trading days/week (gold; crypto is 24/7 so a bit shorter)
  if(wk<9) return _r1(wk)+' weeks';
  return _r1(d/21.7)+' months';
}
function updateBtHints(){
  const tf=(document.getElementById('bt_timeframe')||{}).value||'M5';
  const perDay=Math.round(1440/_tfMin(tf));
  const bars=parseInt((document.getElementById('bt_bars')||{}).value)||0;
  const now=bars? ' Now '+bars+' ≈ <b>'+_barsSpan(bars,tf)+'</b>.' : '';
  _setHint('bt_bars','Recent candles — the span depends on the timeframe. On '+tf+': '+perDay+
    ' ≈ 1 day, '+(perDay*5)+' ≈ 1 week, '+Math.round(perDay*21.7)+' ≈ 1 month.'+now+
    ' Use ≥ a few thousand for a meaningful result.');
  _setHint('ov_trend_ma_period','Trend length in candles. On '+tf+': 20 ≈ '+_candleTime(20,tf)+
    ' (tuned), 12 ≈ '+_candleTime(12,tf)+', 6 ≈ '+_candleTime(6,tf)+'.');
  _setHint('ov_er_period','Lookback in candles for the Efficiency Ratio. On '+tf+', 20 ≈ '+
    _candleTime(20,tf)+'. Tuned 20.');
  const ep=parseInt((document.getElementById('ov_trend_ema_period')||{}).value)||200;
  _setHint('ov_trend_ema_period','EMA200 strategy: EMA length in candles. On '+tf+', '+ep+' ≈ '+
    _candleTime(ep,tf)+'.');
}
function updateCfgHints(){
  const tf=(document.getElementById('cfg_TIMEFRAME')||{}).value||'M5';
  const v=parseInt((document.getElementById('cfg_TREND_MA_PERIOD')||{}).value)||12;
  _setHint('cfg_TIMEFRAME','Candle size for the trend filter. At '+v+' candles the trend MA spans '+
    _candleTime(v,tf)+' on '+tf+'. (Restart to apply.)');
  _setHint('cfg_TREND_MA_PERIOD','MA length in candles. On '+tf+', '+v+' candles ≈ '+_candleTime(v,tf)+
    '. Bigger = slower & smoother, fewer flips.');
  const ev=parseInt((document.getElementById('cfg_TREND_EMA_PERIOD')||{}).value)||200;
  _setHint('cfg_TREND_EMA_PERIOD','EMA200 Trend strategy only: EMA length in candles. On '+tf+', '+ev+
    ' candles ≈ '+_candleTime(ev,tf)+'. Long above the EMA, short when a candle closes below it.');
}
async function toggleBacktest(){
  const p=document.getElementById('btpanel'); p.classList.toggle('open');
  if(p.classList.contains('open')){
    const sel=document.getElementById('bt_strategy');
    if(!sel.options.length){
      let d; try{ d=await (await fetch('/api/config')).json(); }catch(e){ return; }
      sel.innerHTML=(d.strategies||[]).filter(s=>s.key!=='pullback_scalp')
        .map(s=>'<option value="'+s.key+'">'+esc(s.name)+'</option>').join('');
      // default symbol/timeframe/strategy to the LIVE config so the trend length
      // (MA period is in candles) matches how the bot actually runs.
      const g=d.settings||{};
      if(g.STRATEGY) sel.value=g.STRATEGY.value;
      if(g.SYMBOL) document.getElementById('bt_symbol').value=g.SYMBOL.value;
      if(g.TIMEFRAME) document.getElementById('bt_timeframe').value=g.TIMEFRAME.value;
    }
    updateBtHints();
    p.scrollIntoView({behavior:'smooth'});
  }
}
function cell(label,val,cls){ return '<div class="cell"><b class="'+(cls||'')+'">'+val+'</b><small>'+label+'</small></div>'; }
async function runBacktest(){
  const ovKeys=['trend_ma_period','trend_ema_period','reentry_pullback','trail_start','trail_giveback',
    'max_entry_range_ratio','min_er','er_period','grid_step','lot_step','max_trades','basket_stop'];
  const overrides={};
  ovKeys.forEach(k=>{ const v=document.getElementById('ov_'+k).value.trim();
    if(v!=='') overrides[k]=v; });
  const body={ strategy:document.getElementById('bt_strategy').value,
    symbol:document.getElementById('bt_symbol').value,
    timeframe:document.getElementById('bt_timeframe').value,
    bars:document.getElementById('bt_bars').value,
    spread:document.getElementById('bt_spread').value,
    commission:document.getElementById('bt_commission').value,
    overrides:overrides };
  const msg=document.getElementById('btmsg'); msg.style.color='var(--muted)'; msg.textContent='running… (pulling history + replaying)';
  document.getElementById('btstats').style.display='none';
  document.getElementById('btmeta').textContent=''; document.getElementById('btexits').textContent='';
  let j; try{ j=await (await fetch('/api/backtest',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})).json(); }
  catch(e){ msg.style.color='var(--red)'; msg.textContent='request failed'; return; }
  if(!j.ok){ msg.style.color='var(--red)'; msg.textContent='✗ '+(j.msg||'failed'); return; }
  const r=j.result, s=r.stats;
  msg.style.color='var(--green)'; msg.textContent='✓ done';
  const ov=r.overrides&&Object.keys(r.overrides).length
    ? ' · overrides: '+Object.entries(r.overrides).map(([k,v])=>k+'='+v).join(', ') : '';
  document.getElementById('btmeta').textContent =
    r.symbol+' · '+r.timeframe+' · '+r.bars+' bars · '+r.from+' → '+r.to+
    ' · spread '+r.spread+' · commission $'+r.commission+ov;
  const net=s.total_pnl||0;
  document.getElementById('btstats').style.display='grid';
  document.getElementById('btstats').innerHTML =
    cell('Net P&L', (net>=0?'+$':'-$')+Math.abs(net).toFixed(2), net>=0?'win':'loss')+
    cell('Trades', s.count||0)+
    cell('Win rate', (s.win_rate||0)+'%')+
    cell('Profit factor', s.profit_factor==null?'—':s.profit_factor)+
    cell('Avg / trade', '$'+(s.avg||0).toFixed(2))+
    cell('Best / Worst', '$'+(s.best||0).toFixed(2)+' / $'+(s.worst||0).toFixed(2));
  const ex={}; (r.trades||[]).forEach(t=>{ ex[t.reason]=(ex[t.reason]||0)+1; });
  document.getElementById('btexits').textContent = 'exits: '+
    Object.entries(ex).map(([k,v])=>k+' '+v).join(' · ');
}
function color(line){
  if(/TARGET HIT|Closed/.test(line)) return 'g';
  if(/STOP|FAILED|KILL/.test(line)) return 'r';
  if(/grid|Adding|add /.test(line)) return 'a';
  if(/Connected|open first/.test(line)) return 'b';
  return 'm';
}
let lastProbe = null;   // stopped-mode trend/price from /api/trend_probe
async function probeTrend(){
  try {
    const r = await (await fetch('/api/trend_probe')).json();
    lastProbe = (r && r.ok) ? r : null;   // ok:false (incl. running) -> clear
  } catch(e) { /* keep the previous value on a transient error */ }
}
async function probeBreakout(){
  const meta=document.getElementById('brkmeta'), body=document.getElementById('brkbody');
  if(!meta||!body) return;
  let r; try{ r=await (await fetch('/api/breakout_prob')).json(); }catch(e){ return; }
  if(!r||!r.ok){ meta.textContent=''; body.textContent = (r&&r.msg)?('— '+r.msg):'—'; return; }
  const sideUp = r.side==='green';
  const sideTxt = r.side==='green' ? "last candle GREEN" : (r.side==='red' ? "last candle RED" : "last candle DOJI");
  const biasCol = r.bias==='BULLISH' ? 'var(--green)' : 'var(--red)';
  meta.innerHTML = '· '+r.perc+'% step · '+esc(sideTxt)+' · bias '
    + '<b style="color:'+biasCol+'">'+esc(r.bias)+'</b> · hit-rate '
    + '<b>'+(r.profitability!=null?r.profitability:0)+'%</b> · '
    + (r.samples||0)+' samples'+(r.running===false?' (stopped: live probe)':'');
  // table: one row per level — UP% (green) and DOWN% (red), with the level price
  let rows='';
  const up=r.up||[], dn=r.dn||[], upl=r.up_levels||[], dnl=r.dn_levels||[];
  for(let i=0;i<up.length;i++){
    const upb=Math.max(0,Math.min(100,up[i])), dnb=Math.max(0,Math.min(100,dn[i]));
    rows += '<tr>'
      + '<td style="text-align:right;color:var(--muted);padding:2px 8px">L'+i+(i===0?' (touch)':'')+'</td>'
      + '<td style="text-align:right;color:var(--green);padding:2px 6px;white-space:nowrap">'+up[i].toFixed(2)+'%</td>'
      + '<td style="width:120px;padding:2px 4px"><div style="background:#21262d;border-radius:3px;height:8px"><div style="background:var(--green);height:8px;border-radius:3px;width:'+upb+'%"></div></div></td>'
      + '<td style="text-align:right;color:var(--red);padding:2px 6px;white-space:nowrap">'+dn[i].toFixed(2)+'%</td>'
      + '<td style="width:120px;padding:2px 4px"><div style="background:#21262d;border-radius:3px;height:8px"><div style="background:var(--red);height:8px;border-radius:3px;width:'+dnb+'%"></div></div></td>'
      + '<td style="text-align:right;color:var(--muted);font-size:10.5px;padding:2px 8px;white-space:nowrap">▲'+(upl[i]!=null?upl[i]:'')+' / ▼'+(dnl[i]!=null?dnl[i]:'')+'</td>'
      + '</tr>';
  }
  body.innerHTML = '<table style="border-collapse:collapse;width:100%">'
    + '<tr style="color:var(--muted);font-size:10.5px;text-transform:uppercase;letter-spacing:.04em">'
    + '<td></td><td style="text-align:right;padding:2px 6px">High ≥ +N%</td><td></td>'
    + '<td style="text-align:right;padding:2px 6px">Low ≤ −N%</td><td></td>'
    + '<td style="text-align:right;padding:2px 8px">level price</td></tr>'
    + rows + '</table>';
}
async function refresh(){
  let s;
  try { s = await (await fetch('/api/status')).json(); } catch(e){ return; }
  const st = s.status;
  // Event-driven trades refresh: only refetch the (filtered) history table when a
  // basket actually closes — i.e. the closed-basket count changes — instead of
  // polling it every few seconds. This is the big cut in trade-data loading.
  if (st.stats && st.stats.count !== lastClosedCount) {
    if (lastClosedCount !== null) refreshTrades();
    lastClosedCount = st.stats.count;
  }
  document.getElementById('run').textContent = st.running ? 'running' : 'stopped';
  document.getElementById('run').className = 'pill ' + (st.running?'on':'off');
  document.getElementById('start').disabled = st.running;
  document.getElementById('mode').textContent = st.dry_run ? 'DRY-RUN' : 'LIVE ORDERS';
  document.getElementById('mode').style.color = st.dry_run ? 'var(--amber)':'var(--red)';
  document.getElementById('acct').textContent =
     st.account ? ('#'+st.account+' '+(st.is_demo?'DEMO':'REAL')) : '';
  if(st.strategy){
    const se=document.getElementById('strat');
    se.textContent = '⚙ '+st.strategy.name;
    se.title = st.strategy.description || '';
  }
  const pnl = st.basket_pnl ?? 0;
  const pe = document.getElementById('pnl');
  pe.textContent = (pnl>=0?'+$':'-$') + Math.abs(pnl).toFixed(2);
  pe.className = 'big ' + (pnl>=0?'g':'r');
  const worst = st.basket_worst ?? 0;
  const we = document.getElementById('worst');
  we.textContent = (worst>=0?'$':'-$') + Math.abs(worst).toFixed(2);
  we.className = worst<0 ? 'r' : 'm';
  document.getElementById('count').textContent = st.basket_count ?? 0;
  document.getElementById('side').textContent =
     (st.basket_direction ? st.basket_direction + (st.basket_hedged ? ' ⇄ hedged' : '') : '—');
  (function(){
    const oe=document.getElementById('openedAt'); if(!oe) return;
    const ts=st.basket_open_ts;
    if(!ts || !((st.basket_count||0)>0)){ oe.textContent='—'; return; }
    const d=new Date(ts*1000), p=n=>String(n).padStart(2,'0');
    const ago=Math.max(0,Math.floor(Date.now()/1000-ts)), mins=Math.floor(ago/60), secs=ago%60;
    oe.textContent = p(d.getHours())+':'+p(d.getMinutes())+':'+p(d.getSeconds())+
                     '  ('+(mins>0?mins+'m ':'')+secs+'s ago)';
  })();
  document.getElementById('action').textContent = st.last_action || 'idle';
  // Active filters: which shared entry filters are gating new entries right now.
  (function(){
    const fe=document.getElementById('activeFilters'); if(!fe) return;
    const rows = st.active_filters || [];
    if(!rows.length){ fe.innerHTML='<span style="opacity:.6">none</span>'; return; }
    fe.innerHTML = rows.map(function(r){
      const col = r.on ? 'var(--blue)' : 'var(--muted,#888)';
      const dec = r.on ? '' : 'opacity:.6;text-decoration:line-through';
      return '<span style="display:inline-block;margin:2px 0 2px 4px;padding:1px 8px;'
        +'border:1px solid '+col+';color:'+col+';border-radius:999px;font-size:11px;'+dec+'">'
        +esc(r.t)+'</span>';
    }).join('');
  })();
  // Daily P&L gate: realized since PKT reset, vs the target / loss limit.
  (function(){
    const de = document.getElementById('daily');
    const tgt = Number(st.daily_target||0), lim = Number(st.daily_loss_limit||0);
    if(tgt<=0 && lim>=0){ de.textContent='off'; de.className='m'; return; }
    const r = Number(st.daily_realized||0);
    const money=(x)=>(x>=0?'+$':'-$')+Math.abs(x).toFixed(2);
    let parts=[money(r)];
    if(tgt>0) parts.push('/ +$'+tgt.toFixed(0));
    if(lim<0) parts.push('(stop -$'+Math.abs(lim).toFixed(0)+')');
    de.textContent = parts.join(' ') + (st.daily_done ? '  — DONE for the day' : '');
    de.className = st.daily_done ? 'g' : (r<0 ? 'r' : 'm');
    de.style.fontWeight = st.daily_done ? '700' : '';
  })();
  // Recovery breakdown (layered strategy): show parked vs live recovery scalps.
  const ui = st.strategy_ui || {};
  // Regime Router: show the detected regime + which sub-strategy is active.
  (function(){
    const rr = document.getElementById('regimerow');
    if(!rr) return;
    if(ui.regime){
      const names={grid_basket_scalp_structure:'Structure',grid_basket_scalp_ma_cross:'MA Cross',
        grid_basket_scalp_supertrend:'Supertrend',grid_basket_scalp_engulf_recovery:'Engulf-Recovery',
        grid_basket_scalp_layered:'Layered',grid_basket_scalp:'Plain Scalp'};
      const sub = names[ui.active] || (ui.active||'—');
      document.getElementById('rv_regime').textContent = ui.regime + '  →  ' + sub;
      rr.style.display='';
    } else { rr.style.display='none'; }
  })();
  const rb = document.getElementById('recovbox');
  if(ui.recovery_active){
    rb.style.display='';
    const mny=(x)=>{const n=Number(x||0); return '<span class="'+(n>=0?'g':'r')+'">'+(n>=0?'+$':'-$')+Math.abs(n).toFixed(2)+'</span>';};
    document.getElementById('rv_parked').innerHTML =
       ui.parked_count+' legs · '+mny(ui.parked_pnl)+' <span class=m>/ closes at +$'+ui.parked_target+'</span>';
    document.getElementById('rv_recov').innerHTML =
       ui.recovery_count+' legs · '+mny(ui.recovery_pnl)+' <span class=m>/ scalps at +$'+ui.recovery_target+'</span>';
    document.getElementById('rv_banked').innerHTML = mny(ui.recovery_banked);
    // The button now ARMS a guarded recovery burst (routed via the strategy); it
    // opens one burst (recovery_legs) when the group is empty and the guards pass,
    // never past the hard cap. Disable only when the recovery group is already full.
    const arb = document.getElementById('addrecov');
    const rcnt = Number(ui.recovery_count || 0);
    const rmax = Math.max(1, Number(ui.recovery_legs || 6));
    const full = rcnt >= rmax;
    arb.disabled = full;
    arb.style.opacity = full ? '.45' : '1';
    arb.style.cursor = full ? 'not-allowed' : 'pointer';
    arb.textContent = '+ Add recovery burst';
    document.getElementById('addrecov_hint').textContent =
       full ? ('recovery full ('+rcnt+'/'+rmax+')') : ('recovery '+rcnt+'/'+rmax+' · guarded, click to add');
  } else { rb.style.display='none'; }
  // When STOPPED, the engine isn't computing anything, so fall back to the
  // on-demand trend probe (lastProbe) for trend/price/spread/symbol.
  const pr = (!st.running && lastProbe) ? lastProbe : null;
  const symVal = st.running ? st.symbol : (pr ? pr.symbol : st.symbol);
  const bidVal = st.running ? st.bid : (pr ? pr.bid : null);
  const askVal = st.running ? st.ask : (pr ? pr.ask : null);
  const spreadVal = st.running ? st.spread : (pr ? pr.spread : null);
  const trendVal = st.running ? st.trend : (pr ? pr.trend : null);
  document.getElementById('symbol').textContent = symVal || '—';
  document.getElementById('px').textContent =
     (bidVal!=null)? (bidVal+' / '+askVal) : '—';
  document.getElementById('spread').textContent =
     (spreadVal!=null)? ('$'+spreadVal) : '—';
  const tr = document.getElementById('trend');
  tr.textContent = (trendVal || '—') + (!st.running && trendVal ? ' ·stopped' : '');
  tr.className = trendVal==='BUY'?'g':(trendVal==='SELL'?'r':'');
  document.getElementById('equity').textContent =
     (st.equity!=null)? (st.equity+' '+st.currency) : '—';
  const c = st.config;
  document.getElementById('tp').textContent = '+$'+c.PROFIT_TARGET;
  document.getElementById('sl').textContent = '$'+c.BASKET_STOP;
  document.getElementById('grid').textContent = '$'+c.GRID_STEP;
  document.getElementById('max').textContent = c.MAX_TRADES;
  document.getElementById('lot').textContent = c.LOT;
  document.getElementById('ma').textContent = c.TREND_MA_PERIOD;
  document.getElementById('tf').textContent = c.TIMEFRAME;
  document.getElementById('loop').textContent = c.LOOP_SECONDS + 's';
  document.getElementById('warn').textContent = st.dry_run
     ? 'DRY-RUN mode: the bot logs decisions but sends no real orders. Set DRY_RUN=False in config.py to place demo orders.'
     : 'LIVE ORDERS mode on a ' + (st.is_demo?'DEMO':'REAL') + ' account.';
  updateManual(st);
  const log = document.getElementById('log');
  const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 30;
  log.innerHTML = s.logs.map(l=>'<span class="'+color(l)+'">'+
     l.replace(/&/g,'&amp;').replace(/</g,'&lt;')+'</span>').join('\\n');
  if(atBottom) log.scrollTop = log.scrollHeight;
}
function fmtDur(s){
  if(s<60) return s+'s';
  const m=Math.floor(s/60), r=s%60; return m+'m '+r+'s';
}
function to12h(hms){            // "17:22:55" -> "5:22:55 PM" (PKT wall-clock string)
  const p=(hms||'').split(':'); if(p.length<2) return hms||'';
  let h=parseInt(p[0],10); if(isNaN(h)) return hms;
  const ap=h>=12?'PM':'AM'; h=h%12; if(h===0) h=12;
  return h+':'+p[1]+(p[2]!==undefined?':'+p[2]:'')+' '+ap;
}
function setRing(id, pct, color){
  const el=document.getElementById(id);
  el.style.setProperty('--pct', Math.max(0,Math.min(100,pct)));
  if(color) el.style.setProperty('--c', color);
}
function drawChart(trades){ // trades come newest-first; chart wants oldest-first
  const svg=document.getElementById('chart');
  const chron=[...trades].reverse();
  if(chron.length===0){ svg.innerHTML=''; return; }
  let cum=0; const pts=chron.map(t=>{ cum+=t.pnl; return cum; });
  const min=Math.min(0,...pts), max=Math.max(0,...pts);
  const span=(max-min)||1, W=600, H=120, n=pts.length;
  const x=i=> n===1?W/2:(i/(n-1))*W;
  const y=v=> H-((v-min)/span)*H;
  const zero=y(0);
  let d=pts.map((v,i)=>(i===0?'M':'L')+x(i).toFixed(1)+' '+y(v).toFixed(1)).join(' ');
  const last=pts[pts.length-1];
  const col=last>=0?'#3fb950':'#f85149';
  svg.innerHTML =
    '<line x1="0" y1="'+zero.toFixed(1)+'" x2="600" y2="'+zero.toFixed(1)+'" stroke="#30363d" stroke-dasharray="4 4"/>'+
    '<path d="'+d+'" fill="none" stroke="'+col+'" stroke-width="2"/>';
}
let curRange='today';     // default: today only, so the dashboard opens light (not full history)
let lastClosedCount=null; // last seen closed-basket count; a change => a basket closed => refetch trades
let curStrat='';        // '' until set from the active strategy on first load
let curSym='';          // '' until set from the active symbol on first load
let filtInit=false;
function setRange(r, btn){
  curRange=r;
  document.querySelectorAll('.fbtn').forEach(b=>b.classList.remove('active'));
  if(btn) btn.classList.add('active');
  document.getElementById('dayPick').value='';
  refreshTrades();
}
function pickDay(v){
  if(!v) return;
  curRange=v;
  document.querySelectorAll('.fbtn').forEach(b=>b.classList.remove('active'));
  refreshTrades();
}
function pickStrat(v){ curStrat=v; refreshTrades(); }
function pickSym(v){ curSym=v; refreshTrades(); }
function rangeLabel(d){
  const sym = (curSym==='all') ? 'ALL SYMBOLS' : curSym;
  const strat = (curStrat==='all') ? 'ALL STRATEGIES'
    : ((d.strategies||[]).find(x=>x.key===curStrat)||{}).name || curStrat;
  let when;
  if(curRange==='all') when='all time';
  else if(curRange==='today') when='today '+d.today;
  else if(curRange==='yesterday') when='yesterday '+d.yesterday;
  else when=curRange;
  return '· '+sym+' · '+strat+' · '+when;
}
async function refreshTrades(){
  if(!filtInit){ curStrat=''; curSym=''; }  // first time: let server default to active
  const q='/api/trades?range='+encodeURIComponent(curRange)+
          (curStrat?('&strategy='+encodeURIComponent(curStrat)):'')+
          (curSym?('&symbol='+encodeURIComponent(curSym)):'');
  let d; try{ d=await (await fetch(q)).json(); }catch(e){ return; }
  if(!filtInit){ curStrat=d.strategy; curSym=d.symbol; filtInit=true; }
  const s=d.stats, trades=d.trades;
  document.getElementById('rangelabel').textContent = rangeLabel(d);
  // populate symbol dropdown (rebuild only when the option set changes)
  const yp=document.getElementById('symPick');
  const yopts=[{symbol:'all',count:(d.symbols||[]).reduce((a,x)=>a+x.count,0)}].concat(d.symbols||[]);
  const wantSym=yopts.map(o=>o.symbol+':'+o.count).join(',');
  if(yp.dataset.opts!==wantSym){
    yp.dataset.opts=wantSym;
    yp.innerHTML=yopts.map(o=>'<option value="'+o.symbol+'">'+
      (o.symbol==='all'?'All symbols':o.symbol)+' ('+o.count+')'+
      (o.symbol===d.active_symbol?' ●':'')+'</option>').join('');
  }
  yp.value=curSym;
  // populate strategy dropdown (rebuild only when the option set changes)
  const sp=document.getElementById('stratPick');
  const opts=[{key:'all',name:'All strategies',count:(d.strategies||[]).reduce((a,x)=>a+x.count,0)}]
             .concat(d.strategies||[]);
  const wantStrat=opts.map(o=>o.key+':'+o.count).join(',');
  if(sp.dataset.opts!==wantStrat){
    sp.dataset.opts=wantStrat;
    sp.innerHTML=opts.map(o=>'<option value="'+o.key+'">'+o.name+' ('+o.count+')'+
      (o.key===d.active_strategy?' ●':'')+'</option>').join('');
  }
  sp.value=curStrat;
  // populate the day dropdown (only when the set of days changes)
  const sel=document.getElementById('dayPick');
  const want=(d.days||[]).join(',');
  if(sel.dataset.days!==want){
    sel.dataset.days=want;
    sel.innerHTML='<option value="">Pick a day…</option>'+
      (d.days||[]).map(day=>'<option value="'+day+'">'+day+'</option>').join('');
  }
  if(['all','today','yesterday'].indexOf(curRange)===-1) sel.value=curRange;
  document.getElementById('winpct').textContent = (s.win_rate||0)+'%';
  document.getElementById('winsub').textContent = (s.wins||0)+' W / '+(s.losses||0)+' L';
  setRing('ring-win', s.win_rate||0, '#3fb950');
  const gp=s.gross_profit||0, gl=Math.abs(s.gross_loss||0), tot=gp+gl;
  document.getElementById('gprofit').textContent = '$'+gp.toFixed(2);
  document.getElementById('gloss').textContent = '-$'+gl.toFixed(2);
  setRing('ring-profit', tot? gp/tot*100:0);
  setRing('ring-loss',   tot? gl/tot*100:0);
  const net=document.getElementById('netpnl'), np=s.total_pnl||0;
  net.textContent=(np>=0?'+$':'-$')+Math.abs(np).toFixed(2);
  net.className='big '+(np>=0?'win':'loss');
  document.getElementById('tcount').textContent=s.count||0;
  document.getElementById('tavg').textContent='$'+(s.avg||0).toFixed(2);
  document.getElementById('tbw').textContent='$'+(s.best||0).toFixed(2)+' / $'+(s.worst||0).toFixed(2);
  document.getElementById('tpf').textContent= s.profit_factor==null?'—':s.profit_factor;
  const tb=document.getElementById('trows');
  if(!trades.length){ tb.innerHTML='<tr><td colspan="8" class="empty">No baskets closed yet.</td></tr>'; }
  else{
    tb.innerHTML=trades.map(t=>{
      const cls=t.pnl>=0?'win':'loss';
      const time=to12h((t.closed||'').split(' ')[1]||'')||t.closed;
      const pnl=(t.pnl>=0?'+$':'-$')+Math.abs(t.pnl).toFixed(2);
      const hb = t.hedged ? '<span class="hedgebadge">HEDGE</span>' : '';
      const worst = (t.worst_pnl!=null && t.worst_pnl!==undefined)
            ? ((t.worst_pnl<0?'-$':'$')+Math.abs(t.worst_pnl).toFixed(2)) : '—';
      const wcls = (t.worst_pnl!=null && t.worst_pnl<0) ? 'loss' : '';
      return '<tr><td>'+t.id+'</td><td>'+time+'</td><td>'+t.side+hb+'</td><td>'+t.orders+
             '</td><td>'+fmtDur(t.duration_sec)+'</td><td>'+t.reason+
             '</td><td class="'+wcls+'" title="worst this basket floated (MAE)">'+worst+
             '</td><td class="'+cls+'">'+pnl+'</td></tr>';
    }).join('');
  }
  drawChart(trades);
}
// Self-scheduling pollers: each fires again only AFTER its previous call
// finishes (success or error), so a slow server can never pile up overlapping
// requests and swamp the browser's ~6-connection-per-host limit (which is what
// made the dashboard feel laggy under load). The number is the GAP between a
// response and the next request, not a fixed cadence.
function poll(fn, gap){
  (async function loop(){
    try { await fn(); } catch(e){ /* ignore and keep looping */ }
    setTimeout(loop, gap);
  })();
}
poll(refresh, 1000);         // live status (also triggers a trades refresh when a basket closes)
poll(refreshTrades, 60000);  // safety-net only (day rollover / missed events); live refresh is event-driven in refresh()
poll(probeTrend, 5000);      // live trend while STOPPED (no-op when running)
poll(probeBreakout, 8000);   // Breakout Probability (running or stopped)
refresh();
refreshTrades();
</script>
</body></html>
"""


@app.route("/")
def index():
    return render_template_string(PAGE)


def _live_filter_rows(strat):
    """Entry filters for this strategy with their CURRENT on/off state, for the
    dashboard's 'Active filters' row. ADX honors the live ADX_FILTER_ENABLED switch
    (it can be turned off fleet-wide even when the strategy configures it)."""
    cls = type(strat)
    rows = []
    if getattr(cls, "entries_on_new_bar_only", False):
        rows.append({"t": f"Entries on {cls.entry_bar_tf} bar close", "on": True})
    thr = getattr(cls, "adx_min", 0) or 0
    if thr and thr > 0:
        rows.append({"t": f"ADX({int(cls.adx_period)})≥{thr:g} on {cls.adx_tf}",
                     "on": bool(getattr(config, "ADX_FILTER_ENABLED", True))})
    if getattr(cls, "macd_filter", False):
        rows.append({"t": f"MACD({int(cls.macd_fast)},{int(cls.macd_slow)},"
                          f"{int(cls.macd_signal)}) on {cls.macd_tf}", "on": True})
    # SuperTrend AI v2's own entry filters (live on/off from config).
    if getattr(cls, "key", "") == "supertrend_ai_v2":
        rows.append({"t": "Stop stepping (in trade dir)",
                     "on": bool(getattr(config, "STAIV2_REQUIRE_STEP", True))})
        rows.append({"t": f"DI confirm({int(getattr(config,'STAIV2_DI_PERIOD',14))}) "
                          f"on {getattr(config,'STAIV2_DI_TF','M5')}",
                     "on": bool(getattr(config, "STAIV2_DI_FILTER", True))})
    return rows


@app.route("/api/status")
def api_status():
    if _engine is not None:
        st = dict(_engine.status)
        st["running"] = _is_running() and st.get("running", False)
    else:
        _s = strategies.get_strategy(config.STRATEGY, config)
        _eff = _s.params() if hasattr(_s, "params") else {}
        st = {"running": False, "dry_run": config.DRY_RUN,
              "stats": store.compute_stats(store.load_trades()),
              "strategy": {"key": _s.key, "name": _s.name,
                           "description": _s.description}, "config": {
            "LOT": _eff.get("LOT", config.LOT),
            "MAX_TRADES": _eff.get("MAX_TRADES", config.MAX_TRADES),
            "GRID_STEP": _eff.get("GRID_STEP", config.GRID_STEP),
            "PROFIT_TARGET": _eff.get("PROFIT_TARGET", config.PROFIT_TARGET),
            "BASKET_STOP": _eff.get("BASKET_STOP", config.BASKET_STOP),
            "TREND_MA_PERIOD": _eff.get("TREND_MA_PERIOD", config.TREND_MA_PERIOD),
            "TREND_EMA_PERIOD": _eff.get("TREND_EMA_PERIOD", config.TREND_EMA_PERIOD),
            "REENTRY_PULLBACK": _eff.get("REENTRY_PULLBACK", config.REENTRY_PULLBACK),
            "TRAIL_START": _eff.get("TRAIL_START", config.TRAIL_START),
            "TRAIL_GIVEBACK": _eff.get("TRAIL_GIVEBACK", config.TRAIL_GIVEBACK),
            "TIMEFRAME": config.TIMEFRAME, "SYMBOL": config.SYMBOL,
            "LOOP_SECONDS": config.LOOP_SECONDS}}
    try:
        st["active_filters"] = _live_filter_rows(
            strategies.get_strategy(config.STRATEGY, config))
    except Exception:
        st.setdefault("active_filters", [])
    # Staged manual-control values (set while stopped, apply on START) so the UI can
    # reflect them before the engine is running.
    if not st.get("running"):
        p = _pending
        rng = p.get("range")
        st["pending"] = {
            "trend_override": p.get("trend_override"),
            "price_range": (list(rng) if rng and rng[0] is not None else None),
            "basket_stop": p.get("basket_stop"),
            "kill_price": p.get("kill_price"),
            "paused": bool(p.get("paused", False)),
        }
    return jsonify({"status": st, "logs": list(LOGS)})


def _probe_trend():
    """Read the live trend/price for the configured strategy & symbol WITHOUT a
    running engine (read-only: connect, read, disconnect). Returns a dict or None.
    Call ONLY when the engine is not running — MT5 must not be touched from two
    threads at once (the running engine owns it)."""
    import mt5_client as mt5c
    from strategies.base import Context
    connected_here = False
    try:
        if not mt5c.is_connected():
            try:
                mt5c.connect()           # handles TERMINAL_PATH + demo/live guard
            except SystemExit:
                return None
            connected_here = True
        symbol = mt5c.resolve_symbol()
        tick = mt5c.get_tick(symbol)
        if tick is None:
            return None
        strat = strategies.get_strategy(config.STRATEGY, config)
        ctx = Context(symbol, tick, [], 0.0, None, mt5c, config)
        try:
            trend = strat.signal(ctx)
        except Exception:
            trend = None
        return {"trend": trend or "FLAT", "bid": tick.bid, "ask": tick.ask,
                "spread": round(tick.ask - tick.bid, 5), "symbol": symbol}
    except Exception:
        return None
    finally:
        # Leave the terminal as we found it when the engine isn't running.
        if connected_here and not _is_running():
            try:
                mt5c.shutdown()
            except Exception:
                pass


@app.route("/api/trend_probe")
def api_trend_probe():
    """Live trend/price while the engine is STOPPED, so the dashboard can show the
    trend before you start. No-op when running (status already reports it)."""
    with _lock:
        if _is_running():
            return jsonify({"ok": False, "running": True})
        data = _probe_trend()
    if not data:
        return jsonify({"ok": False, "msg": "trend unavailable"})
    return jsonify({"ok": True, **data})


def _probe_breakout():
    """Compute the Breakout Probability from live bars while the engine is STOPPED
    (read-only connect/read/disconnect, like _probe_trend). Returns the dict or None."""
    import mt5_client as mt5c
    from strategies.base import Context
    from strategies.breakout_prob import compute_breakout_prob
    connected_here = False
    try:
        if not mt5c.is_connected():
            try:
                mt5c.connect()
            except SystemExit:
                return None
            connected_here = True
        symbol = mt5c.resolve_symbol()
        tick = mt5c.get_tick(symbol)
        if tick is None:
            return None
        ctx = Context(symbol, tick, [], 0.0, None, mt5c, config)
        tf = getattr(config, "BRKPROB_TF", None) or config.TIMEFRAME
        bars = ctx.bars_at(tf, int(getattr(config, "BRKPROB_LOOKBACK", 2000) or 2000))
        if not bars or len(bars) < 3:
            return None
        return compute_breakout_prob(
            bars,
            perc=float(getattr(config, "BRKPROB_PERC", 1.0) or 1.0),
            levels=int(getattr(config, "BRKPROB_LEVELS", 5) or 5))
    except Exception:
        return None
    finally:
        if connected_here and not _is_running():
            try:
                mt5c.shutdown()
            except Exception:
                pass


@app.route("/api/breakout_prob")
def api_breakout_prob():
    """Breakout Probability (Zeiierman). While RUNNING, the engine stashes it in status;
    while STOPPED, compute it on demand from live bars. tf/%/levels come from the config."""
    with _lock:
        if _is_running() and _engine is not None:
            bp = dict(_engine.status).get("breakout_prob")
            if bp:
                return jsonify({"ok": True, "running": True, **bp})
            return jsonify({"ok": False, "running": True, "msg": "warming up"})
        data = _probe_breakout()
    if not data:
        return jsonify({"ok": False, "msg": "breakout prob unavailable"})
    return jsonify({"ok": True, "running": False, **data})


def _trade_day(t):
    """Local date string 'YYYY-MM-DD' a basket closed on."""
    return (t.get("closed") or "")[:10]


# Records made before strategy-tagging existed were all the original logic, so
# they belong to Strategy 1 ("grid_trend").
_LEGACY_STRATEGY = "grid_trend"


def _trade_strategy(t):
    return t.get("strategy") or _LEGACY_STRATEGY


def _trade_symbol(t):
    return t.get("symbol") or "?"


@app.route("/api/trades")
def api_trades():
    """Trade history + stats, filtered by strategy, symbol and day.

    ?strategy = all | <strategy key>   (default: the currently active strategy)
    ?symbol   = all | <symbol>         (default: the currently active symbol)
    ?range    = all | today | yesterday | YYYY-MM-DD   (default: all)

    Symbol and strategy each default to what config.py has selected now, so the
    dashboard opens showing ONLY the current strategy on the current symbol.
    """
    all_trades = store.load_trades()

    # symbols present in the data (exact broker names, e.g. XAUUSDm / EURUSDm)
    present_syms = sorted({_trade_symbol(t) for t in all_trades if _trade_symbol(t) != "?"})
    # the active symbol = a present symbol matching config.SYMBOL (EURUSD->EURUSDm),
    # else config.SYMBOL itself (shows 0 until it trades).
    active_symbol = next((s for s in present_syms
                          if s.upper().startswith(config.SYMBOL.upper())), config.SYMBOL)

    strat = request.args.get("strategy") or config.STRATEGY
    sym = request.args.get("symbol") or active_symbol

    def match_strat(t):
        return strat == "all" or _trade_strategy(t) == strat

    def match_sym(t):
        return sym == "all" or _trade_symbol(t) == sym

    # combined strategy + symbol filter
    trades = [t for t in all_trades if match_strat(t) and match_sym(t)]

    # --- date filter ---
    rng = request.args.get("range", "all")
    today = date.today().isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    if rng == "today":
        selected = [t for t in trades if _trade_day(t) == today]
    elif rng == "yesterday":
        selected = [t for t in trades if _trade_day(t) == yesterday]
    elif rng == "all":
        selected = trades
    else:  # a specific YYYY-MM-DD
        selected = [t for t in trades if _trade_day(t) == rng]

    days = sorted({_trade_day(t) for t in trades if _trade_day(t)}, reverse=True)

    # strategy selector: counts within the current SYMBOL filter
    scount = {}
    for t in all_trades:
        if match_sym(t):
            scount[_trade_strategy(t)] = scount.get(_trade_strategy(t), 0) + 1
    strat_list = [{"key": s["key"], "name": s["name"], "count": scount.get(s["key"], 0)}
                  for s in strategies.list_strategies()]

    # symbol selector: counts within the current STRATEGY filter
    ycount = {}
    for t in all_trades:
        if match_strat(t):
            ycount[_trade_symbol(t)] = ycount.get(_trade_symbol(t), 0) + 1
    sym_names = list(present_syms)
    if active_symbol not in sym_names:
        sym_names.insert(0, active_symbol)
    sym_list = [{"symbol": s, "count": ycount.get(s, 0)} for s in sym_names]

    return jsonify({
        "trades": list(reversed(selected)),
        "stats": store.compute_stats(selected),
        "range": rng, "days": days, "today": today, "yesterday": yesterday,
        "strategy": strat, "strategies": strat_list, "active_strategy": config.STRATEGY,
        "symbol": sym, "symbols": sym_list, "active_symbol": active_symbol,
    })


@app.route("/api/export")
def api_export():
    """One-shot data export for the local pull.py tool. Bundles, as ONE JSON:
      * the bot's REAL trades from MT5 deal history (magic-filtered) — the source
        of truth, since trades.json has been unreliable,
      * account snapshot, settings.json, trades.json, backups, and recent logs.
    Read-only; protected by the same dashboard password. ?days=N (default 7)."""
    import MetaTrader5 as mt5
    import datetime as _dt
    import os as _os
    import glob as _glob
    import json as _json

    days = int(request.args.get("days", 7))
    out = {"exported_at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "magic": config.MAGIC, "days": days, "running": _is_running()}

    # --- MT5 deal history (authoritative) ---
    deals = []
    err = None
    try:
        if not mt5.initialize():
            err = f"mt5 initialize failed: {mt5.last_error()}"
        else:
            frm = _dt.datetime.now() - _dt.timedelta(days=days)
            to = _dt.datetime.now() + _dt.timedelta(days=1)
            TYPE = {mt5.DEAL_TYPE_BUY: "BUY", mt5.DEAL_TYPE_SELL: "SELL"}
            ENTRY = {0: "IN", 1: "OUT", 2: "INOUT", 3: "OUT_BY"}
            for d in (mt5.history_deals_get(frm, to) or []):
                if d.magic != config.MAGIC:
                    continue
                deals.append({
                    "time": _dt.datetime.utcfromtimestamp(d.time).strftime("%Y-%m-%d %H:%M:%S"),
                    "ticket": d.ticket, "order": d.order, "position_id": d.position_id,
                    "symbol": d.symbol, "type": TYPE.get(d.type, d.type),
                    "entry": ENTRY.get(d.entry, d.entry), "volume": d.volume,
                    "price": d.price, "profit": d.profit, "swap": d.swap,
                    "commission": d.commission, "fee": getattr(d, "fee", 0.0),
                    "comment": d.comment})
            acc = mt5.account_info()
            if acc is not None:
                out["account"] = {"login": acc.login, "server": acc.server,
                                  "balance": acc.balance, "equity": acc.equity,
                                  "currency": acc.currency,
                                  "is_demo": acc.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO}
    except Exception as e:  # never let the export crash the dashboard
        err = repr(e)
    out["deals"] = deals
    out["deals_error"] = err

    # --- data files (best-effort) ---
    def _read(path):
        try:
            with open(path, encoding="utf-8") as f:
                return _json.load(f)
        except Exception as e:
            return {"_error": repr(e)}

    here = _os.path.dirname(_os.path.abspath(__file__))
    ddir = _os.path.join(here, "data")
    out["settings"] = _read(_os.path.join(ddir, "settings.json"))
    out["trades"] = _read(_os.path.join(ddir, "trades.json"))
    out["backups"] = {_os.path.basename(p): _read(p)
                      for p in sorted(_glob.glob(_os.path.join(ddir, "backups", "*.json")))}
    out["logs"] = list(LOGS)
    return jsonify(out)


@app.route("/api/start", methods=["POST"])
def api_start():
    global _engine, _thread
    with _lock:
        if _is_running():
            return jsonify({"ok": False, "msg": "already running"})
        _engine = TradingEngine(log_fn=_log_sink)
        _apply_pending(_engine)                    # apply controls staged while stopped
        _thread = threading.Thread(target=_engine.run, daemon=True)
        _thread.start()
    return jsonify({"ok": True})


@app.route("/api/stop", methods=["POST"])
def api_stop():
    with _lock:
        if _engine is not None:
            _log_sink("[UI] KILL SWITCH pressed — stopping and closing basket.")
            # The engine closes AND records any open basket as it winds down,
            # so we only need to signal it here.
            _engine.stop_event.set()
    return jsonify({"ok": True})


def _need_engine():
    """The live engine if it is running, else None (manual controls need it)."""
    return _engine if (_engine is not None and _is_running()) else None


@app.route("/api/trend/<mode>", methods=["POST"])
def api_trend(mode):
    """Manual trend override: auto | buy | sell. Staged when stopped, applied on START."""
    value = {"buy": "BUY", "sell": "SELL"}.get(mode.lower())  # else -> auto
    with _lock:
        _pending["trend_override"] = value
        eng = _need_engine()
        if eng is not None:
            eng.set_trend_override(value)
            _log_sink(f"[UI] Manual trend set to {value or 'AUTO'}.")
        else:
            _log_sink(f"[UI] Trend staged to {value or 'AUTO'} — applies on START.")
    return jsonify({"ok": True, "pending": eng is None, "trend_override": value})


@app.route("/api/range", methods=["POST"])
def api_range():
    """Set the manual entry price band. low/high from form or query."""
    with _lock:
        try:
            low = float(request.values["low"])
            high = float(request.values["high"])
        except (KeyError, ValueError, TypeError):
            return jsonify({"ok": False, "msg": "invalid range"})
        _pending["range"] = (low, high)
        eng = _need_engine()
        if eng is not None:
            eng.set_price_range(low, high)
            _log_sink(f"[UI] Manual price range set to {min(low,high)}-{max(low,high)}.")
        else:
            _log_sink(f"[UI] Price range staged to {min(low,high)}-{max(low,high)} — applies on START.")
    return jsonify({"ok": True, "pending": eng is None})


@app.route("/api/range/clear", methods=["POST"])
def api_range_clear():
    """Clear the price band back to auto."""
    with _lock:
        _pending["range"] = (None, None)
        eng = _need_engine()
        if eng is not None:
            eng.set_price_range(None, None)
            _log_sink("[UI] Manual price range cleared (auto).")
        else:
            _log_sink("[UI] Price range staged to AUTO — applies on START.")
    return jsonify({"ok": True, "pending": eng is None})


@app.route("/api/pause/<mode>", methods=["POST"])
def api_pause(mode):
    """Pause/resume opening NEW orders. mode = on|off|toggle. While paused the
    engine keeps managing and closing any OPEN basket (target/stop still fire) but
    opens no new basket or grid leg."""
    with _lock:
        m = mode.lower()
        eng = _need_engine()
        if eng is not None:
            new = (not eng._read_paused()) if m == "toggle" else (m == "on")
            eng.set_paused(new)
            _log_sink(f"[UI] {'PAUSED — no new orders' if new else 'RESUMED — opening new orders'}.")
        else:
            cur = bool(_pending.get("paused", False))
            new = (not cur) if m == "toggle" else (m == "on")
            _log_sink(f"[UI] Start {'PAUSED' if new else 'ACTIVE'} staged — applies on START.")
        _pending["paused"] = new
    return jsonify({"ok": True, "paused": new, "pending": eng is None})


@app.route("/api/basket_stop", methods=["POST"])
def api_basket_stop():
    """Live-set the basket stop WITHOUT restarting the engine. Params (form/query):
      mode  = default | dollar | price | off   (default: dollar if a value is given)
      value = the $ amount (dollar mode) or the price level (price mode)."""
    with _lock:
        mode = (request.values.get("mode", "") or "").strip().lower()
        value = request.values.get("value", "")
        if not mode:
            mode = "dollar" if value not in ("", None) else "default"
        _pending["basket_stop"] = {"mode": mode, "value": value}
        eng = _need_engine()
        if eng is None:
            _log_sink(f"[UI] Basket stop staged ({mode}"
                      f"{' ' + str(value) if value not in ('', None) else ''}) — applies on START.")
            return jsonify({"ok": True, "pending": True, "basket_stop_mode": mode,
                            "basket_stop": value, "basket_stop_price": value})
        eng.set_basket_stop(mode, value)
        st = eng._stop_status()
        m = st["basket_stop_mode"]
        if m == "off":
            _log_sink("[UI] Basket stop DISABLED — NO catastrophe cap (demo).")
        elif m == "price":
            _log_sink(f"[UI] Basket stop = PRICE level {st['basket_stop_price']} (live).")
        elif m == "dollar":
            _log_sink(f"[UI] Basket stop = ${st['basket_stop']:.2f} (live).")
        else:
            _log_sink("[UI] Basket stop reset to strategy default.")
    return jsonify({"ok": True, **st})


@app.route("/api/clear_data", methods=["POST"])
def api_clear_data():
    """Clear this instance's stored trade history AND reset the daily P&L gate, so
    the dashboard starts monitoring from zero. The current trades.json is backed up
    first (data/backups/). Works whether the engine is running or stopped. Any OPEN
    position is left untouched (this is not a close/flatten)."""
    with _lock:
        eng = _need_engine()
        if eng is not None:
            res = eng.clear_data()                 # engine resets its in-memory stats too
        else:
            n = store.clear_trades(backup=True)     # stopped: clear the files directly
            try:
                dsp = os.path.join(config.DATA_DIR, "daily_state.json")
                if os.path.exists(dsp):
                    os.remove(dsp)
            except OSError:
                pass
            res = {"cleared": n}
        _log_sink(f"[UI] Cleared all trade data & P&L ({res.get('cleared', 0)} rounds). "
                  f"Monitoring fresh.")
    return jsonify({"ok": True, **res})


@app.route("/api/kill_price", methods=["POST"])
def api_kill_price():
    """Arm the PRICE kill switch: when the market reaches `price`, STOP the whole
    engine (close everything, no reopen). Side (rise/fall) is auto-detected."""
    with _lock:
        price = request.values.get("price")
        _pending["kill_price"] = price
        eng = _need_engine()
        if eng is None:
            _log_sink(f"[UI] Kill price staged @ {price} — applies on START.")
            return jsonify({"ok": True, "pending": True})
        eng.set_kill_price(price)
        kp = eng.status.get("kill_price")
        if kp is not None:
            _log_sink(f"[UI] KILL SWITCH armed @ {kp} "
                      f"({eng.status.get('kill_side') or 'auto'}).")
        else:
            _log_sink("[UI] Kill switch not armed (missing/invalid price).")
    return jsonify({"ok": True})


@app.route("/api/kill_price/clear", methods=["POST"])
def api_kill_price_clear():
    """Disarm the price kill switch."""
    with _lock:
        _pending["kill_price"] = None
        eng = _need_engine()
        if eng is not None:
            eng.set_kill_price(None)
            _log_sink("[UI] Kill switch disarmed.")
        else:
            _log_sink("[UI] Kill price staged OFF — applies on START.")
    return jsonify({"ok": True, "pending": eng is None})


@app.route("/api/strategy", methods=["POST"])
def api_strategy():
    """Change the active STRATEGY fleet-friendly: persist to settings.json and
    restart the engine so it takes effect (STRATEGY is a restart-only setting —
    this closes any open basket, like the Config tab). `value` from form/query."""
    key = (request.values.get("value", "") or "").strip()
    known = {s["key"] for s in strategies.list_strategies()}
    if key not in known:
        return jsonify({"ok": False, "msg": f"unknown strategy {key!r}"})
    try:
        clean = config.apply_settings({"STRATEGY": key}, persist=True)
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)})
    _log_sink(f"[UI] Strategy set to {key} (persisted).")
    restarted, restart_error = True, None
    if _is_running():
        _log_sink("[UI] Restarting engine to apply new strategy...")
        restarted, restart_error = _restart_engine()
        _log_sink("[UI] Engine restarted; new strategy live." if restarted
                  else f"[UI] Restart FAILED: {restart_error}")
    return jsonify({"ok": restarted, "strategy": key, "applied": clean,
                    "restarted": restarted, "restart_error": restart_error})


@app.route("/api/order/<side>", methods=["POST"])
def api_order(side):
    """Open a market order instantly (buy|sell); ignores the price range."""
    with _lock:
        eng = _need_engine()
        if eng is None:
            return jsonify({"ok": False, "msg": "engine not running"})
        direction = {"buy": "BUY", "sell": "SELL"}.get(side.lower())
        if direction is None:
            return jsonify({"ok": False, "msg": "bad side"})
        try:
            count = max(1, int(request.args.get("count", 1)))
        except (TypeError, ValueError):
            count = 1
        eng.queue_command("open", direction, count)
        _log_sink(f"[UI] Manual {direction} x{count} order queued.")
    return jsonify({"ok": True})


@app.route("/api/recovery", methods=["POST"])
def api_recovery():
    """Arm ONE manual recovery burst (layered strategy). Unlike /api/order it does
    NOT open legs directly — it routes through the strategy, which opens the burst
    only while a basket is parked and the entry guards (support/room + RSI) pass, and
    never past the hard leg cap. Safe to click repeatedly; no basket bloat."""
    with _lock:
        eng = _need_engine()
        if eng is None:
            return jsonify({"ok": False, "msg": "engine not running"})
        eng.queue_command("recovery")
        _log_sink("[UI] Recovery burst requested (guarded, routed via strategy).")
    return jsonify({"ok": True})


@app.route("/api/close", methods=["POST"])
def api_close():
    """Close the current basket now, WITHOUT stopping the engine."""
    with _lock:
        eng = _need_engine()
        if eng is None:
            return jsonify({"ok": False, "msg": "engine not running"})
        eng.queue_command("close")
        _log_sink("[UI] Manual close-basket queued.")
    return jsonify({"ok": True})


def _restart_engine():
    """Stop the running engine (closing/recording any open basket) and start a
    fresh one, so restart-only settings (STRATEGY/SYMBOL/TIMEFRAME) take effect.
    Returns (ok, msg). Shared by the manual restart button and config auto-restart."""
    global _engine, _thread
    with _lock:
        if _engine is not None and _is_running():
            _log_sink("[UI] Restarting engine to apply settings...")
            _engine.stop_event.set()
        t = _thread
    if t is not None:
        t.join(timeout=30)          # wait for the old loop to close out cleanly
    with _lock:
        if _is_running():
            return False, "engine did not stop in time"
        _engine = TradingEngine(log_fn=_log_sink)
        _thread = threading.Thread(target=_engine.run, daemon=True)
        _thread.start()
    return True, None


@app.route("/api/config", methods=["GET"])
def api_config_get():
    """Current editable settings + the strategy list for the Config tab."""
    return jsonify({
        "settings": config.editable_settings(),
        "strategies": strategies.list_strategies(),
        "running": _is_running(),
    })


@app.route("/api/config", methods=["POST"])
def api_config_set():
    """Validate + apply + persist settings from the Config tab.

    Live values (lot, targets, grid, stop, ...) take effect on the next loop.
    STRATEGY / SYMBOL / TIMEFRAME only take effect after an engine restart.
    """
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    # Snapshot the restart-only keys BEFORE applying, so we restart ONLY when one
    # actually CHANGES. The Config form always SENDS strategy/symbol/timeframe, so
    # keying off presence restarted the engine (closing the open basket) on every
    # save — e.g. saving just LOT. Compare values instead.
    _before = {k: getattr(config, k, None)
               for k in config._EDITABLE if config._EDITABLE[k][2]}
    try:
        clean = config.apply_settings(data, persist=True)
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)})
    restart_keys = [k for k in clean
                    if config._EDITABLE[k][2] and clean[k] != _before.get(k)]
    _log_sink(f"[UI] Config saved: {clean}")
    # A restart is only *needed* if a restart-only key changed while running.
    restart_needed = bool(restart_keys) and _is_running()
    restarted = False
    restart_error = None
    if restart_needed:
        # Auto-restart so the new STRATEGY/SYMBOL/TIMEFRAME takes effect without
        # the user having to stop/start the bot on the server manually.
        _log_sink(f"[UI] Auto-restarting engine to apply: {', '.join(restart_keys)}")
        restarted, restart_error = _restart_engine()
        if restarted:
            _log_sink("[UI] Engine auto-restarted; new settings live.")
        else:
            _log_sink(f"[UI] Auto-restart FAILED: {restart_error}")
    return jsonify({
        "ok": True,
        "applied": clean,
        "restart_needed": restart_needed,
        "restart_keys": restart_keys,
        "restarted": restarted,
        "restart_error": restart_error,
    })


@app.route("/api/backtest", methods=["POST"])
def api_backtest():
    """Replay a strategy over MT5 history and return stats + trades."""
    import backtest
    d = request.get_json(silent=True) or request.form.to_dict() or {}
    try:
        res = backtest.run_backtest(
            strategy_key=d.get("strategy") or config.STRATEGY,
            symbol=(d.get("symbol") or config.SYMBOL).strip(),
            timeframe=d.get("timeframe") or "M1",
            count=int(d.get("bars") or 5000),
            spread=(d.get("spread") if d.get("spread") not in (None, "") else None),
            commission=float(d.get("commission") or 0.0),
            overrides=(d.get("overrides") if isinstance(d.get("overrides"), dict) else None),
        )
        return jsonify({"ok": True, "result": res})
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)})


@app.route("/api/restart", methods=["POST"])
def api_restart():
    """Manual restart button: stop the engine (closing/recording any basket) and
    start a fresh one, so a new STRATEGY / SYMBOL / TIMEFRAME takes effect."""
    ok, msg = _restart_engine()
    return jsonify({"ok": True}) if ok else jsonify({"ok": False, "msg": msg})


if __name__ == "__main__":
    host = getattr(config, "DASHBOARD_HOST", "127.0.0.1")
    port = int(getattr(config, "DASHBOARD_PORT", 5000))
    pw = (getattr(config, "DASHBOARD_PASSWORD", "") or "").strip()
    where = "127.0.0.1" if host in ("127.0.0.1", "localhost") else host
    _inst = getattr(config, "INSTANCE", "") or "(default)"
    _term = getattr(config, "TERMINAL_PATH", "") or "(running terminal)"
    print(f"Instance '{_inst}'  terminal: {_term}")
    print(f"Dashboard at http://{where}:{port}  (Ctrl-C to quit the server)")
    if host not in ("127.0.0.1", "localhost") and not pw:
        print("WARNING: bound to the network with NO password set. "
              "Set DASHBOARD_PASSWORD in config.py before sharing.")
    app.run(host=host, port=port, debug=False, threaded=True)
