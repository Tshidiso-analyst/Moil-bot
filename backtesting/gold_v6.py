"""Independent gold research models; no order routing."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from backtesting.gold_model_selection import select_model

def signals(d):
    o,h,l,c=(d[k] for k in ("open","high","low","close"))
    hi=h.shift().rolling(20).max()
    lo=l.shift().rolling(20).min()
    atr=pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1).rolling(14).mean()
    fast=c.ewm(span=20,adjust=False).mean()
    slow=c.ewm(span=50,adjust=False).mean()
    def side(b,s):
        return np.select([b,s],[1,-1],default=0)
    return {
        "sweep":side((l<lo)&(c>lo)&(c>o),(h>hi)&(c<hi)&(c<o)),
        "continuation":side((fast>slow)&(l<=fast)&(c>fast)&(c>h.shift()),(fast<slow)&(h>=fast)&(c<fast)&(c<l.shift())),
        "breakout":side((c>hi)&(c-o>atr),(c<lo)&(o-c>atr)),
        "fvg_retest":side((l.shift()>h.shift(3))&(l<=l.shift())&(c>l.shift())&(c>o),(h.shift()<l.shift(3))&(h>=h.shift())&(c<h.shift())&(c<o))
    },atr

def replay(d, sig, atr, specs, balance, virtual, rr):
    factor=float(specs["zar_per_price_unit_per_lot"])
    fee=float(specs["commission_zar_per_lot_per_side"])
    slip=max(.01,float(specs["slippage"]))
    minimum=float(specs["min_lot"]); step=float(specs["lot_step"]); maximum=float(specs["max_lot"])
    if not all(np.isfinite(x) and x>0 for x in (factor,minimum,step,maximum)) or fee<0:
        raise ValueError("Invalid broker specifications")
    start=balance; peak=balance; dd=0.; trades=[]; rejects={}; pos=None; day=None; entries=0; day_start=balance
    def reject(k): rejects[k]=rejects.get(k,0)+1
    times=d.index; values=d[["open","high","low","close","spread"]].to_numpy()
    for i in range(1,len(d)):
        t=times[i]; o,h,l,c,sp=values[i]; sp*=.001
        ny=t.tz_convert("America/New_York")
        if day!=ny.date(): day=ny.date(); entries=0; day_start=balance
        if pos is None and sig[i-1]:
            side=int(sig[i-1]); prev=values[i-1,4]*.001
            if t-times[i-1]!=pd.Timedelta(minutes=1): reject("gap"); continue
            if not (8<=ny.hour<16 or 8<=t.tz_convert("Europe/London").hour<16): reject("session"); continue
            if entries>=10 or balance<=day_start*.95 or balance<=0: reject("daily_guard"); continue
            if not np.isfinite(atr[i-1]): reject("warmup"); continue
            entry=o+(prev if side>0 else 0)+side*slip
            dist=max(float(atr[i-1])*1.5,prev*2+.02)
            stop=entry-side*dist; target=entry+side*dist*rr
            risk=(dist+slip)*factor+2*fee
            cap=min(.02,maximum,balance*.01/risk)
            lot=balance*.01/risk if virtual else np.floor((cap+1e-12)/step)*step
            if not virtual and (lot<minimum or lot*risk>balance*.01+1e-9): reject("minimum_lot_risk"); continue
            pos=(side,entry,stop,target,lot,risk*lot,t); entries+=1
        if pos is None: continue
        side,entry,stop,target,lot,risk,opened=pos
        off=sp if side<0 else 0
        bidopen=o+off; high=h+off; low=l+off
        exit_price=None
        if side>0 and low<=stop: exit_price=min(stop,bidopen)
        elif side<0 and high>=stop: exit_price=max(stop,bidopen)
        elif (side>0 and high>=target) or (side<0 and low<=target): exit_price=target
        elif t-opened>=pd.Timedelta(hours=1) or i==len(d)-1: exit_price=c+off
        if exit_price is not None:
            pnl=(side*(exit_price-entry)-slip)*factor*lot-2*fee*lot
            balance+=pnl; peak=max(peak,balance); dd=max(dd,100*(peak-balance)/peak)
            trades.append(dict(entry_time=str(opened),time=str(t+pd.Timedelta(minutes=1)),pnl=pnl,net_R=pnl/risk))
            pos=None
    gains=sum(max(0,x["pnl"]) for x in trades); losses=sum(max(0,-x["pnl"]) for x in trades)
    return dict(starting_balance=start,ending_realized_balance=balance,closed=len(trades),win_rate=sum(x["pnl"]>0 for x in trades)/len(trades) if trades else None,profit_factor=gains/losses if losses else None,max_closed_drawdown_pct=dd,rejected=rejects,trades=trades,virtual=virtual)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--data",default="market_data/gold_validation/XAUUSD_M1.csv")
    p.add_argument("--specs",default="broker_specs.json")
    p.add_argument("--out",default="gold_v6_report.json")
    a=p.parse_args()
    d=pd.read_csv(a.data)
    d["timestamp"]=pd.to_datetime(d.timestamp,utc=True)
    d=d.sort_values("timestamp").set_index("timestamp")
    v=d[["open","high","low","close","spread"]]
    if d.index.has_duplicates or not np.isfinite(v.to_numpy()).all() or (v.spread<0).any() or (v.low<=0).any() or (v.high<v[["open","close","low"]].max(axis=1)).any() or (v.low>v[["open","close"]].min(axis=1)).any():
        raise ValueError("Invalid candle data")
    specs=json.loads(Path(a.specs).read_text(encoding="utf-8-sig"))["XAUUSD"]
    candidates,atr=signals(d); results={}; research={}
    for name,sig in candidates.items():
        for rr in (1.5,2.0):
            key=f"{name}_{rr}R"
            print("Research:",key,flush=True)
            r=replay(d,sig,atr.to_numpy(),specs,500,True,rr)
            results[key]=r
            research[key]=[(x["entry_time"],x["time"],x["net_R"]) for x in r["trades"]]
    selection=select_model(research,"2026-10-01 00:00:00+00:00","2026-11-01 00:00:00+00:00")
    for name,sig in candidates.items():
        for rr in (1.5,2.0):
            for balance in (500,1000):
                key=f"{name}_{rr}R_broker_{balance}"
                print("Broker sizing:",key,flush=True)
                results[key]=replay(d,sig,atr.to_numpy(),specs,balance,False,rr)
    report=dict(models=results,selection=selection,execution_ready=False)
    Path(a.out).write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({"selection":selection,"models":{k:{x:y for x,y in v.items() if x!="trades"} for k,v in results.items()}},indent=2))
if __name__=="__main__":
    main()
