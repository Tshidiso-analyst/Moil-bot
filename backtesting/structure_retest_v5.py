"""Research-only sequential BOS/retest replay. No broker orders."""
import argparse
import json
from pathlib import Path
import pandas as pd
import numpy as np
from backtesting.two_market_replay import _bars

def run(directory, balance=500., start="2026-08-19", end="2026-12-01"):
    f=_bars(pd.read_csv(Path(directory)/"XAUUSD_M1.csv")).reset_index(drop=True)
    f["spread_price"]=pd.to_numeric(f.spread,errors="raise")*.001
    if not np.isfinite(f.spread_price).all() or (f.spread_price<=0).any():
        raise ValueError("Invalid spread")
    if not np.isfinite(balance) or balance<=0:
        raise ValueError("Invalid balance")
    initial=balance
    factor=17.44
    f["hi"]=f.high.shift().rolling(20).max()
    f["lo"]=f.low.shift().rolling(20).min()
    f["range20"]=(f.high-f.low).rolling(20).mean()
    f["continuous"]=f.timestamp.diff().eq(pd.Timedelta(minutes=1)).rolling(20).sum().eq(20)
    decision=f.timestamp+pd.Timedelta(minutes=1)
    for tf,m in (("M5",5),("M15",15),("H1",60)):
        h=_bars(pd.read_csv(Path(directory)/f"XAUUSD_{tf}.csv"))
        q=pd.DataFrame({"available":h.timestamp+pd.Timedelta(minutes=m),tf:h.close.diff(9).where(h.timestamp.diff(9)==pd.Timedelta(minutes=9*m))})
        f[tf]=pd.merge_asof(pd.DataFrame({"decision":decision}),q,left_on="decision",right_on="available",tolerance=pd.Timedelta(minutes=m))[tf]
    f=f[(f.timestamp>=pd.Timestamp(start,tz="UTC"))&(f.timestamp<pd.Timestamp(end,tz="UTC"))]
    zone=None
    pending=None
    pos=None
    day=None
    entries=0
    day_balance=balance
    peak=balance
    drawdown=0.
    trades=[]
    counts=dict(breaks=0,retests=0,risk_rejected=0,daily_rejected=0,gap_rejected=0)
    previous=None
    for i,row in enumerate(f.itertuples(index=False)):
        t=row.timestamp
        ny=t.tz_convert("America/New_York")
        london=t.tz_convert("Europe/London")
        active=8<=ny.hour<16 or 8<=london.hour<16
        if day!=ny.date():
            day=ny.date()
            entries=0
            day_balance=balance
        gap=previous is not None and t-previous!=pd.Timedelta(minutes=1)
        previous=t
        if gap:
            zone=None
            if pending:
                counts["gap_rejected"]+=1
            pending=None
        if pending and pos is None:
            side,stop,spread=pending
            pending=None
            entry=row.open+(spread+.01 if side==1 else -.01)
            distance=side*(entry-stop)
            risk=(distance+.01)*factor
            if not active or entries>=10 or balance<=day_balance*.95:
                counts["daily_rejected"]+=1
            elif distance<=spread+.02 or risk>balance*.01:
                counts["risk_rejected"]+=1
            else:
                pos=(side,entry,stop,entry+side*distance*2,t,i)
                entries+=1
        if pos:
            side,entry,stop,target,opened,j=pos
            ask=row.spread_price if side==-1 else 0
            op,hi,lo,close=(row.open+ask,row.high+ask,row.low+ask,row.close+ask)
            loss=lo<=stop if side==1 else hi>=stop
            win=hi>=target if side==1 else lo<=target
            reason=None
            if loss:
                price=min(op,stop) if side==1 else max(op,stop)
                reason="stop"
            elif win:
                price=target
                reason="target"
            elif i-j>=29:
                price=close
                reason="timeout"
            if reason:
                pnl=(side*(price-entry)-.01)*factor
                balance+=pnl
                trades.append(dict(opened=str(opened),closed=str(t),side=side,pnl=pnl,balance=balance,reason=reason))
                pos=None
        equity=balance
        if pos:
            side,entry,stop,target,opened,j=pos
            equity+=(side*(row.close+(row.spread_price if side==-1 else 0)-entry)-.01)*factor
        peak=max(peak,equity)
        drawdown=max(drawdown,(peak-equity)/peak*100)
        if not row.continuous or not active:
            zone=None
            continue
        if zone:
            side,level,created=zone
            if i-created>20 or side*(row.close-level)<-row.range20*.25:
                zone=None
            elif i>created and row.low<=level+row.range20*.1 and row.high>=level-row.range20*.1 and side*(row.close-level)>0 and side*(row.close-row.open)>0:
                counts["retests"]+=1
                zone=None
                if pos is None and all(side*getattr(row,tf)>0 for tf in ("M5","M15","H1")):
                    stop=min(row.low,level)-.01 if side==1 else max(row.high,level)+row.spread_price+.01
                    pending=(side,stop,row.spread_price)
        if zone is None and pending is None:
            side=1 if row.close>row.hi else -1 if row.close<row.lo else 0
            if side:
                zone=(side,row.hi if side==1 else row.lo,i)
                counts["breaks"]+=1
    return dict(status="research_only",starting_balance=initial,ending_balance=balance,net_realized=balance-initial,closed=len(trades),win_rate=sum(t["pnl"]>0 for t in trades)/len(trades) if trades else None,max_close_mark_drawdown_pct=drawdown,open_at_end=pos is not None,counts=counts,trades=trades,note="Rolling 20-bar structure proxy, M1 retest within 20 bars, M5/M15/H1 trend alignment, 2R or 30-bar timeout, fixed .01 lot and FX, previous spread for entry, approximate bar spread for exits, no commission/margin/news. Stop-first ambiguity; gap losses can exceed planned risk. Daily guard uses realized balance. No orders.")
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="market_data/scalping")
    p.add_argument("--start",default="2026-08-19")
    p.add_argument("--end",default="2026-12-01")
    p.add_argument("--out",default="structure_v5_report.json")
    a=p.parse_args()
    r=run(a.directory,start=a.start,end=a.end)
    Path(a.out).write_text(json.dumps(r,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in r.items() if k!="trades"},indent=2))
if __name__=="__main__":
    main()
