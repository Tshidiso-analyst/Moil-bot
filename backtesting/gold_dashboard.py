"""Render research report without external services."""
import argparse,json,html
from pathlib import Path
from execution.gold_demo_gate import readiness

def render(report):
    esc=lambda x:html.escape(str(x))
    rows=[]
    for name,m in report.get("models",{}).items():
        rows.append("<tr>"+"".join("<td>"+esc(v)+"</td>" for v in (name,m.get("starting_balance"),m.get("ending_realized_balance"),m.get("closed"),m.get("win_rate"),m.get("profit_factor"),m.get("max_closed_drawdown_pct")))+"</tr>")
    gate=readiness(report)
    return '<!doctype html><meta charset="utf-8"><title>Moil-bot research</title><style>body{font:16px system-ui;margin:32px;background:#f4f6f8;color:#172033}table{border-collapse:collapse;background:white}td,th{padding:12px;border:1px solid #ccd4dd}pre{white-space:pre-wrap}</style><h1>Moil-bot XAUUSD</h1><p>Research only — execution disabled. Virtual positions are not broker orders.</p><table><tr><th>Model</th><th>Start</th><th>End</th><th>Closed</th><th>Win rate (fraction)</th><th>Profit factor</th><th>Drawdown %</th></tr>'+''.join(rows)+'</table><h2>Model selection</h2><pre>'+esc(json.dumps(report.get("selection",{}),indent=2))+'</pre><h2>Demo readiness</h2><pre>'+esc(json.dumps(gate,indent=2))+'</pre>'

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--report",default="gold_integrated_report.json")
    p.add_argument("--out",default="gold_dashboard.html")
    a=p.parse_args()
    Path(a.out).write_text(render(json.loads(Path(a.report).read_text(encoding="utf-8-sig"))),encoding="utf-8")
if __name__=="__main__":
    main()
