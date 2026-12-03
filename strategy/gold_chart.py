"""Offline HTML chart; no external dependencies."""
import html
def write_chart(frame,report,path):
    rows=frame.tail(100)[["open","high","low","close"]].to_numpy()
    levels=[float(v) for r in rows for v in r]
    scenarios=[s for s in report["scenarios"] if s["aligned"] and s["retest_zone"] and s["potential_target"] is not None]
    for s in scenarios:
        levels.extend([s["retest_zone"]["low"],s["retest_zone"]["high"],s["potential_target"]])
    lo,hi=min(levels),max(levels)
    def y(v): return 30+440*(hi-v)/max(hi-lo,.001)
    svg=['<svg viewBox="0 0 1000 520" xmlns="http://www.w3.org/2000/svg">']
    for i,(o,h,l,c) in enumerate(rows):
        x=20+i*7
        color="#16846b" if c>=o else "#c34b55"
        svg.append(f'<path d="M{x} {y(h)} V{y(l)}" stroke="{color}"/><rect x="{x-2}" y="{min(y(o),y(c))}" width="4" height="{max(1,abs(y(o)-y(c)))}" fill="{color}"/>')
    for s in scenarios:
        z=s["retest_zone"]; target=s["potential_target"]
        mid=(z["low"]+z["high"])/2
        svg.append(f'<rect x="650" y="{y(z["high"])}" width="300" height="{max(1,y(z["low"])-y(z["high"]))}" fill="#6488da" opacity=".2"/><path d="M713 {y(rows[-1,3])} L790 {y(mid)} L920 {y(target)}" fill="none" stroke="#bd6650" stroke-width="2" stroke-dasharray="6 5"/><text x="800" y="{y(target)-5}" font-size="12">Conditional target {target:.3f}</text>')
    svg.append('</svg>')
    path.write_text('<!doctype html><meta charset="utf-8"><title>Gold research</title><h1>XAUUSD M15 — '+html.escape(report["bias"])+'</h1><p>Conditional research scenarios, not forecasts or orders.</p>'+''.join(svg),encoding="utf-8")
