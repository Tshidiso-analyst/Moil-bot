"""Local read-only MT5 demo dashboard. Never sends orders."""
import json
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

def snapshot(mt5):
    a=mt5.account_info()
    if a is None or a.trade_mode!=mt5.ACCOUNT_TRADE_MODE_DEMO:
        raise RuntimeError("Verified demo account required")
    positions=mt5.positions_get()
    now=datetime.now(timezone.utc)
    deals=mt5.history_deals_get(now-timedelta(days=30),now)
    if positions is None or deals is None:
        raise RuntimeError("Account history unavailable")
    latest=mt5.account_info()
    if latest is None or latest.login!=a.login or latest.trade_mode!=mt5.ACCOUNT_TRADE_MODE_DEMO:
        raise RuntimeError("Account changed")
    gold=lambda x: str(x.symbol).upper() in ("XAUUSD","XAUUSDM")
    return dict(timestamp=now.isoformat(),currency=a.currency,balance=a.balance,equity=a.equity,margin=a.margin,free_margin=a.margin_free,floating_profit=a.profit,positions=[dict(ticket=p.ticket,symbol=p.symbol,volume=p.volume,entry=p.price_open,current=p.price_current,sl=p.sl,tp=p.tp,profit=p.profit) for p in positions if gold(p)],deals=[dict(ticket=d.ticket,time=datetime.fromtimestamp(d.time,timezone.utc).isoformat(),volume=d.volume,profit=d.profit,commission=d.commission,swap=d.swap,fee=getattr(d,"fee",0)) for d in deals if gold(d) and d.entry in (mt5.DEAL_ENTRY_OUT,mt5.DEAL_ENTRY_OUT_BY,mt5.DEAL_ENTRY_INOUT)],execution_ready=False)

PAGE="""<!doctype html><meta charset=utf-8><title>Moil-bot demo</title><style>body{font:16px system-ui;background:#101923;color:#e8eef5;margin:32px}pre{white-space:pre-wrap;background:#1c2936;padding:20px;border-radius:8px}</style><h1>Moil-bot | Demo account</h1><p>Read-only account-wide totals; gold positions and closing deals from last 30 days. No orders.</p><pre id="data">Connecting...</pre><script>async function refresh(){try{let r=await fetch('/snapshot',{cache:'no-store'});document.getElementById('data').textContent=JSON.stringify(await r.json(),null,2)}catch(e){document.getElementById('data').textContent='Connection unavailable'}}refresh();setInterval(refresh,5000)</script>"""

def main():
    import MetaTrader5 as mt5
    if not mt5.initialize():
        raise RuntimeError(str(mt5.last_error()))
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path=="/snapshot":
                try:
                    body=json.dumps(snapshot(mt5)).encode(); status=200
                except Exception as e:
                    body=json.dumps({"error":str(e)}).encode(); status=503
                mime="application/json"
            elif self.path=="/":
                body=PAGE.encode();status=200;mime="text/html; charset=utf-8"
            else:
                body=b"Not found";status=404;mime="text/plain"
            self.send_response(status);self.send_header("Content-Type",mime);self.send_header("Cache-Control","no-store");self.end_headers();self.wfile.write(body)
    try:
        with HTTPServer(("127.0.0.1",8765),Handler) as server:
            print("Demo dashboard: http://127.0.0.1:8765",flush=True)
            server.serve_forever()
    finally:
        mt5.shutdown()
if __name__=="__main__":
    main()
