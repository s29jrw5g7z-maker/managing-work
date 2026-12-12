"""Agent tooling, not product code. A stand-in Solana RPC for containers
where the public RPC answers 429 and no Helius key is available. It answers
the four methods the guard uses (getAccountInfo, getTokenLargestAccounts,
getMultipleAccounts, getTokenAccountsByOwner) from RugCheck's real report
for the mint, so the whole pipeline runs on live coins.
Usage: python rpc_standin.py <port>, then SOLANA_RPC_URL=http://127.0.0.1:<port>"""
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import httpx
cache = {}
def report(mint):
    if mint not in cache:
        cache[mint] = httpx.get(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report", timeout=30).json()
    return cache[mint]
holder_mint = {}  # token account -> (owner, mint)
def handle(method, params):
    if method == "getAccountInfo":
        r = report(params[0]); t = r["token"]
        exts = [{"extension": k, "state": v} for k, v in (r.get("token_extensions") or {}).items() if v not in (None, False)]
        info = {"mintAuthority": t.get("mintAuthority"), "freezeAuthority": t.get("freezeAuthority"),
                "supply": str(t["supply"]), "decimals": t["decimals"], "extensions": exts}
        return {"value": {"owner": r["tokenProgram"], "data": {"parsed": {"type": "mint", "info": info}}}}
    if method == "getTokenLargestAccounts":
        r = report(params[0]); out = []
        for h in r.get("topHolders") or []:
            holder_mint[h["address"]] = h["owner"]
            out.append({"address": h["address"], "amount": str(h["amount"])})
        return {"value": out}
    if method == "getMultipleAccounts":
        return {"value": [{"data": {"parsed": {"info": {"owner": holder_mint[a]}}}} for a in params[0]]}
    if method == "getTokenAccountsByOwner":
        r = report(params[1]["mint"])
        bal = int(r.get("creatorBalance") or 0) if params[0] == r.get("creator") else 0
        return {"value": [{"account": {"data": {"parsed": {"info": {"tokenAmount": {"amount": str(bal)}}}}}}]}
    raise ValueError(method)
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["content-length"])))
        try:
            body = {"jsonrpc": "2.0", "id": 1, "result": handle(req["method"], req["params"])}
        except Exception as e:
            body = {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": repr(e)}}
        print(time.strftime("%H:%M:%S"), req["method"], "error" if "error" in body else "ok", flush=True)
        out = json.dumps(body).encode()
        self.send_response(200); self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out))); self.end_headers(); self.wfile.write(out)
    def log_message(self, *a): pass
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
