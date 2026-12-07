"""Read-only web dashboard over data/grokbot.db, laid out like the desk in the
GROKBOT+JEV videos: one tile per agent, a balance curve, a live feed and the
thresholds the desk believes. Standard library only. Binds to 127.0.0.1 by
default; set DASHBOARD_HOST=0.0.0.0 only on a host you trust (e.g. Railway)."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import CONFIG

SECRET_FIELDS = {"anthropic_api_key", "solana_private_key", "jupiter_api_key", "pumpportal_api_key",
                 "rugcheck_api_key", "slack_webhook_url", "solana_rpc_url"}


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.OperationalError:
        return []


def build_state() -> dict:
    thresholds = {k: v for k, v in asdict(CONFIG).items() if k not in SECRET_FIELDS}
    if not Path(CONFIG.db_path).exists():
        return {"empty": True, "thresholds": thresholds}
    conn = sqlite3.connect(f"file:{CONFIG.db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        scans = _rows(conn, "SELECT COUNT(*) AS n, MAX(ts) AS last FROM scans")[0]
        filter_rows = _rows(conn, "SELECT outcome, reason, COUNT(*) AS n FROM decisions WHERE stage='filter' "
                                  "GROUP BY outcome, reason ORDER BY n DESC")
        debates = _rows(conn, "SELECT COUNT(*) AS n, AVG(analyst_score) AS avg_score, "
                              "SUM(final_outcome='veto') AS vetoes, SUM(final_outcome='pass') AS passes "
                              "FROM debates")[0]
        last_debate = _rows(conn, "SELECT d.mint, d.analyst_score, d.final_outcome, d.unrebutted_count, "
                                  "(SELECT symbol FROM scans s WHERE s.mint=d.mint ORDER BY ts DESC LIMIT 1) AS symbol "
                                  "FROM debates d ORDER BY ts DESC LIMIT 1")
        orders = _rows(conn, "SELECT ts, mint, side, mode, size_sol, price_usd, status FROM orders "
                             "ORDER BY ts DESC LIMIT 15")
        open_pos = _rows(conn, "SELECT mint, symbol, entry_price_usd, peak_price_usd, size_sol, trailing_armed "
                               "FROM positions WHERE status='open'")
        exits = _rows(conn, "SELECT ts, mint, reason, pnl_pct FROM exits ORDER BY ts ASC")
        feed = _rows(conn, "SELECT d.ts, d.mint, d.stage, d.outcome, d.reason, "
                           "(SELECT symbol FROM scans s WHERE s.mint=d.mint ORDER BY ts DESC LIMIT 1) AS symbol "
                           "FROM decisions d ORDER BY d.ts DESC LIMIT 25")
    finally:
        conn.close()

    stack = CONFIG.stack_size_sol
    size = stack * CONFIG.position_size_pct / 100.0
    curve = [{"ts": None, "balance": stack}]
    balance = stack
    for e in exits:
        balance += size * (e["pnl_pct"] or 0.0) / 100.0
        curve.append({"ts": e["ts"], "balance": balance})
    wins = sum(1 for e in exits if (e["pnl_pct"] or 0) > 0)

    return {
        "empty": False,
        "live": CONFIG.live_trading,
        "scans": scans,
        "filter": filter_rows,
        "debates": debates,
        "last_debate": last_debate[0] if last_debate else None,
        "orders": orders,
        "open_positions": open_pos,
        "exits": exits[-15:],
        "wins": wins,
        "losses": len(exits) - wins,
        "curve": curve,
        "balance_sol": balance,
        "position_size_sol": size,
        "feed": feed,
        "thresholds": thresholds,
    }


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>grokbot desk</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#0b0a10;--panel:#15131d;--line:#2a2535;--ink:#e9e6f2;--dim:#8a849a;--pink:#ff4fa3;--green:#3ddc84;--red:#ff5a5a;--amber:#ffb020;--blue:#4f8cff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:13px/1.4 ui-monospace,Menlo,Consolas,monospace;border:3px solid var(--pink);min-height:100vh}
header{display:flex;gap:16px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--line)}
header h1{margin:0;font-size:18px;letter-spacing:1px}.mode{padding:2px 8px;border-radius:4px;font-weight:bold}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;padding:12px}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px;min-height:92px}
.tile h2{margin:0 0 2px;font-size:14px}.tile .sub{color:var(--dim);font-size:11px;margin-bottom:8px}
.big{font-size:20px;font-weight:bold}.dim{color:var(--dim)}.pos{color:var(--green)}.neg{color:var(--red)}
.wide{grid-column:span 2}.full{grid-column:1/-1}
table{width:100%;border-collapse:collapse;font-size:12px}td,th{padding:3px 4px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:220px}
th{color:var(--dim);font-weight:normal}svg{width:100%;height:160px;display:block}
@media(max-width:900px){.grid{grid-template-columns:1fr 1fr}.wide,.full{grid-column:1/-1}}
</style></head><body>
<header><h1>GROKBOT DESK</h1><span class="dim">Claude picks, paper first</span><span id="mode" class="mode"></span><span id="clock" class="dim" style="margin-left:auto"></span></header>
<div class="grid">
 <div class="tile"><h2 style="color:var(--pink)">CHIEF</h2><div class="sub">last debate</div><div id="chief" class="big"></div><div id="chief2" class="dim"></div></div>
 <div class="tile"><h2 style="color:var(--red)">SCAN</h2><div class="sub">finding what moves</div><div id="scan" class="big"></div><div id="scan2" class="dim"></div></div>
 <div class="tile"><h2 style="color:var(--amber)">VET</h2><div class="sub">kill rules, fail closed</div><div id="vet" class="big"></div><div id="vet2" class="dim"></div></div>
 <div class="tile"><h2 style="color:var(--blue)">BEAR</h2><div class="sub">3 objections, mechanical veto</div><div id="bear" class="big"></div><div id="bear2" class="dim"></div></div>
 <div class="tile"><h2 style="color:var(--blue)">SIZE</h2><div class="sub">how much</div><div id="size" class="big"></div><div id="size2" class="dim"></div></div>
 <div class="tile"><h2 style="color:var(--green)">FILLS</h2><div class="sub">execution</div><div id="fills" class="big"></div><div id="fills2" class="dim"></div></div>
 <div class="tile"><h2 style="color:var(--amber)">RISK</h2><div class="sub">-6% stop, trail after +12%</div><div id="risk" class="big"></div><div id="risk2" class="dim"></div></div>
 <div class="tile"><h2 style="color:var(--dim)">SOCIAL / CRAWLER</h2><div class="sub">not built</div><div class="dim">No X/Telegram data source is connected. See SAFETY.md.</div></div>
 <div class="tile full"><h2>BALANCE</h2><div class="sub" id="bal"></div><svg id="curve" viewBox="0 0 1000 160" preserveAspectRatio="none"></svg></div>
 <div class="tile wide"><h2>FEED</h2><div class="sub">every scan decision</div><table id="feed"></table></div>
 <div class="tile wide"><h2>OPEN POSITIONS</h2><div class="sub">managed by RISK every cycle</div><table id="open"></table><h2 style="margin-top:10px">ORDERS</h2><table id="orders"></table></div>
 <div class="tile wide"><h2>VET: rejects by rule</h2><div class="sub">which kill rule fired</div><table id="rules"></table></div>
 <div class="tile wide"><h2>thresholds.py</h2><div class="sub">every number the desk believes</div><table id="thr"></table></div>
</div>
<script>
function el(tag, text, cls){const e=document.createElement(tag); if(text!==undefined&&text!==null) e.textContent=String(text); if(cls) e.className=cls; return e;}
function set(id, text, cls){const e=document.getElementById(id); e.textContent=text; if(cls!==undefined) e.className=cls;}
function short(m){return m? m.slice(0,4)+'…'+m.slice(-4):'';}
function t(ts){return ts? new Date(ts*1000).toLocaleTimeString():'';}
function table(id, head, rows){const tb=document.getElementById(id); tb.replaceChildren(); const tr=el('tr'); head.forEach(h=>tr.appendChild(el('th',h))); tb.appendChild(tr);
  rows.forEach(r=>{const row=el('tr'); r.forEach(c=>{ if(c instanceof Node){const td=el('td'); td.appendChild(c); row.appendChild(td);} else row.appendChild(el('td',c)); }); tb.appendChild(row);});
  if(!rows.length){const row=el('tr'); const td=el('td','nothing yet','dim'); td.colSpan=head.length; row.appendChild(td); tb.appendChild(row);} }
function pct(v){const s=el('span',(v>=0?'+':'')+v.toFixed(2)+'%', v>=0?'pos':'neg'); return s;}
function curve(points){const svg=document.getElementById('curve'); svg.replaceChildren(); if(points.length<2) return;
  const ys=points.map(p=>p.balance); const lo=Math.min(...ys), hi=Math.max(...ys), span=(hi-lo)||1;
  const d=points.map((p,i)=>(i?'L':'M')+(i*1000/(points.length-1)).toFixed(1)+','+(150-((p.balance-lo)/span)*140).toFixed(1)).join(' ');
  const path=document.createElementNS('http://www.w3.org/2000/svg','path'); path.setAttribute('d',d); path.setAttribute('fill','none');
  path.setAttribute('stroke', ys[ys.length-1]>=ys[0]?'#3ddc84':'#ff5a5a'); path.setAttribute('stroke-width','2'); svg.appendChild(path);}
async function tick(){
  set('clock', new Date().toUTCString().slice(17,25)+' UTC');
  let s; try{ s=await (await fetch('/api/state')).json(); }catch(e){ return; }
  set('mode', s.live?'LIVE':'PAPER', 'mode'); document.getElementById('mode').style.background=s.live?'#ff5a5a':'#3ddc84'; document.getElementById('mode').style.color='#000';
  const th=s.thresholds||{}; table('thr',['knob','value'],Object.entries(th).map(([k,v])=>[k,v]));
  if(s.empty){ set('scan','no data yet'); return; }
  const d=s.last_debate; set('chief', d? (d.symbol||short(d.mint)) : '—'); set('chief2', d? `score ${(d.analyst_score??0).toFixed(2)} · ${d.final_outcome} · unrebutted ${d.unrebutted_count}` : 'no debate yet');
  set('scan', s.scans.n||0); set('scan2', 'scans · last '+t(s.scans.last));
  const passes=(s.filter||[]).filter(r=>r.outcome==='pass').reduce((a,r)=>a+r.n,0); const rej=(s.filter||[]).filter(r=>r.outcome!=='pass').reduce((a,r)=>a+r.n,0);
  set('vet', passes+' pass'); set('vet2', rej+' rejected or errored');
  set('bear', (s.debates.vetoes||0)+' vetoes'); set('bear2', (s.debates.n||0)+' debates · avg score '+(s.debates.avg_score||0).toFixed(2));
  set('size', s.position_size_sol.toFixed(3)+' SOL'); set('size2', 'per ticket');
  set('fills', (s.orders||[]).length+' recent'); set('fills2', s.orders&&s.orders[0]? `last ${s.orders[0].side} ${s.orders[0].status} ${t(s.orders[0].ts)}`:'no orders yet');
  set('risk', `${s.wins}W ${s.losses}L`); set('risk2', (s.open_positions||[]).length+' open');
  const start=s.curve[0].balance, now=s.balance_sol; const b=document.getElementById('bal'); b.replaceChildren(el('span',`balance ${now.toFixed(4)} SOL  `), pct((now-start)/start*100));
  curve(s.curve);
  table('feed',['time','token','stage','outcome','reason'],(s.feed||[]).map(f=>[t(f.ts), f.symbol||short(f.mint), f.stage, f.outcome, f.reason||'']));
  table('open',['token','entry','peak','size','trail'],(s.open_positions||[]).map(p=>[p.symbol||short(p.mint), p.entry_price_usd, p.peak_price_usd, p.size_sol, p.trailing_armed?'armed':'—']));
  table('orders',['time','side','mode','size','status'],(s.orders||[]).map(o=>[t(o.ts), o.side, o.mode, o.size_sol, o.status]));
  table('rules',['outcome','rule','count'],(s.filter||[]).map(r=>[r.outcome, r.reason||'', r.n]));
}
tick(); setInterval(tick, 5000);
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/state":
            body = json.dumps(build_state(), default=str).encode()
            ctype = "application/json"
        elif self.path in ("/", "/index.html"):
            body = PAGE.encode()
            ctype = "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


def serve() -> None:
    server = ThreadingHTTPServer((CONFIG.dashboard_host, CONFIG.dashboard_port), Handler)
    print(f"dashboard on http://{CONFIG.dashboard_host}:{CONFIG.dashboard_port}")
    server.serve_forever()
