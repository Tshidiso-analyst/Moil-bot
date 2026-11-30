"""Research-only sequential BOS/retest replay. Never sends orders."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from backtesting.two_market_replay import _bars

def run(directory, start="2026-08-19", end="2026-10-01"):
    d=Path(directory)
    f=_bars(pd.read_csv(d/"XAUUSD_M1.csv")).reset_index(drop=True)
    h=_bars(pd.read_csv(d/"XAUUSD_M5.csv"))
    s=pd.to_numeric(f.spread,errors="raise")*.001
    if not np.isfinite(s).all() or (s<=0).any():
        raise ValueError("Invalid spread")
    decision=f.timestamp+pd.Timedelta(minutes=1)
    # A swing becomes known only after two subsequent completed bars.
    for name,series in (("resistance",h.high),("support",h.low)):
        center=series.shift(2)
        window=series.rolling(5)
        extreme=window.max() if name=="resistance" else window.min()
        h[name]=center.where(center.eq(extreme)&h.timestamp.diff(4).eq(pd.Timedelta(minutes=20))).ffill()
    q=h[["resistance","support"]].copy()
    q["available"]=h.timestamp+pd.Timedelta(minutes=5)
    levels=pd.merge_asof(pd.DataFrame({"decision":decision}),q,left_on="decision",right_on="available",tolerance=pd.Timedelta(minutes=5))
    bias={}
    for tf,m in (("M15",15),("H1",60)):
        t=_bars(pd.read_csv(d/f"XAUUSD_{tf}.csv"))
        z=pd.DataFrame({"available":t.timestamp+pd.Timedelta(minutes=m),"trend":t.close.diff(9).where(t.timestamp.diff(9).eq(pd.Timedelta(minutes=9*m)))})
        bias[tf]=pd.merge_asof(pd.DataFrame({"decision":decision}),z,left_on="decision",right_on="available",tolerance=pd.Timedelta(minutes=m)).trend.to_numpy()
    a,b=pd.Timestamp(start,tz="UTC"),pd.Timestamp(end,tz="UTC")
    if a>=b:
        raise ValueError("Invalid period")
    balance=500.
    peak=balance
    drawdown=0.
    pending=None
    order=None
    position=None
    used=set()
    trades=[]
    rejected={}
    entries=0
    day=None
    day_balance=balance
    signals=0
    def reject(reason):
        rejected[reason]=rejected.get(reason,0)+1
    for i,row in enumerate(f.itertuples()):
        now=row.timestamp
        if now<a or now>=b:
            continue
        local=now.tz_convert("America/New_York")
        if local.date()!=day:
            day=local.date()
            entries=0
            day_balance=balance
        spread=float(s.iloc[i-1] if i else s.iloc[i])
        active=8<=now.tz_convert("Europe/London").hour<16 or 8<=local.hour<16
        if order is not None:
            side,stop,key=order
            order=None
            if i==0 or now-f.timestamp.iloc[i-1]!=pd.Timedelta(minutes=1) or not active:
                reject("stale_or_session")
            elif entries>=10 or balance<=day_balance*.95:
                reject("daily_guard")
            else:
                entry=row.open+(spread+.01 if side==1 else -.01)
                dist=side*(entry-stop)
                risk=(dist+.01)*17.44
                if dist<=spread+.02 or risk>balance*.01 or risk>balance*.03:
                    reject("risk_or_stop")
                else:
                    position={"side":side,"entry":entry,"stop":stop,"target":entry+side*dist*2,"time":str(now),"risk":risk}
                    entries+=1
        if position is not None:
            p=position
            side=p["side"]
            ask=float(s.iloc[i]) if side==-1 else 0.
            op,high,low=row.open+ask,row.high+ask,row.low+ask
            loss=low<=p["stop"] if side==1 else high>=p["stop"]
            win=high>=p["target"] if side==1 else low<=p["target"]
            if loss or win:
                fill=(min(op,p["stop"]) if side==1 else max(op,p["stop"])) if loss else p["target"]
                pnl=(side*(fill-p["entry"])-.01)*17.44
                balance+=pnl
                trades.append(dict(p,exit_time=str(now),pnl=pnl,balance=balance))
                position=None
                peak=max(peak,balance)
                drawdown=max(drawdown,(peak-balance)/peak*100)
            continue
        if i==0 or not active or now-f.timestamp.iloc[i-1]!=pd.Timedelta(minutes=1):
            pending=None
            continue
        if pending is not None:
            side,level,created,key=pending
            invalid=side*(row.close-level)<0 or i-created>30
            if invalid:
                pending=None
            elif i>created and row.low<=level<=row.high and side*(row.close-level)>0 and side*(row.close-row.open)>0:
                signals+=1
                stop=row.low-.01 if side==1 else row.high+float(s.iloc[i])+.01
                order=(side,stop,key)
                used.add(key)
                pending=None
                continue
        for side,name in ((1,"resistance"),(-1,"support")):
            level=levels[name].iloc[i]
            key=(side,float(level))
            if not np.isfinite(level) or key in used:
                continue
            if side*bias["M15"][i]<=0 or side*bias["H1"][i]<=0 or not np.isfinite(bias["M15"][i]+bias["H1"][i]):
                continue
            if side*(f.close.iloc[i-1]-level)<=0 and side*(row.close-level)>0:
                pending=(side,float(level),i,key)
                break
    return {"status":"research_only","start":start,"end":end,"starting_balance":500,"ending_realized_balance":balance,"net_realized":balance-500,"signals":signals,"closed":len(trades),"win_rate":sum(t["pnl"]>0 for t in trades)/len(trades) if trades else None,"closed_balance_drawdown_pct":drawdown,"rejected":rejected,"open_at_end":position,"trades":trades,"note":"One position, fixed .01 lot, 1% planned risk, 10 NY-day entries, 5% realized daily loss guard. Simplified M5 confirmed swing/M1 break and retest, M15/H1 bias, 30-bar expiry, fixed 2R. Approximate bid bars/spread/FX/slippage; no margin, commission, news or floating drawdown. Gap losses can exceed planned risk. No orders or ML."}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="market_data/scalping")
    p.add_argument("--start",default="2026-08-19")
    p.add_argument("--end",default="2026-10-01")
    p.add_argument("--out",default="adaptive_v5_report.json")
    a=p.parse_args()
    result=run(a.directory,a.start,a.end)
    Path(a.out).write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k!="trades"},indent=2))
if __name__=="__main__":
    main()
