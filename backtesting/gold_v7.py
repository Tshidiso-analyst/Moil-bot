"""V7 structure-zone research; no order routing."""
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

def replay(d, sig, atr, specs, balance, virtual, rr, context):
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
        if pos is None and sig[i-1] and balance<5000:
            side=int(sig[i-1]); prev=values[i-1,4]*.001
            if t-times[i-1]!=pd.Timedelta(minutes=1): reject("gap"); continue
            if not (8<=ny.hour<16 or 8<=t.tz_convert("Europe/London").hour<16): reject("session"); continue
            if entries>=10 or balance<=day_start*.95 or balance<=0: reject("daily_guard"); continue
            if not np.isfinite(atr[i-1]): reject("warmup"); continue
            entry=o+(prev if side>0 else 0)+side*slip
            plan=context[i]
            if plan is None or plan[0]!=side:
                reject("no_aligned_zone_retest"); continue
            _,stop,target=plan
            if side<0:
                stop+=prev
                target+=prev
            dist=side*(entry-stop)
            if dist<=prev*2+.02 or side*(target-entry)<rr*dist:
                reject("structure_reward_or_stop"); continue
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

def build_context(d, folder):
    """Use only completed native H1/M15 candles; cache per M15 close."""
    from strategy.gold_zones import detect_zones
    frames={}
    for tf,minutes in (("H1",60),("M15",15)):
        f=pd.read_csv(folder/f"XAUUSD_{tf}.csv")
        f["timestamp"]=pd.to_datetime(f.timestamp,utc=True)+pd.Timedelta(minutes=minutes)
        f=f.sort_values("timestamp").set_index("timestamp")
        if f.index.has_duplicates or not np.isfinite(f[["open","high","low","close"]].to_numpy()).all():
            raise ValueError("Invalid context history")
        frames[tf]=f
    cache={}; plans=[]
    for i,t in enumerate(d.index):
        if i==0:
            plans.append(None); continue
        indices=tuple(f.index.searchsorted(t,side="right") for f in frames.values())
        if indices not in cache:
            h,m=(f.iloc[max(0,j-100):j] for f,j in zip(frames.values(),indices))
            zones=[]
            if len(h)>=50 and len(m)>=50:
                bias=1 if h.close.iloc[-1]>h.close.ewm(span=50,adjust=False).mean().iloc[-1] else -1
                for frame in (h,m):
                    zones.extend(z for z in detect_zones(frame) if z["state"]=="active")
                cache[indices]=(bias,zones)
            else:
                cache[indices]=(0,[])
        bias,zones=cache[indices]
        bar=d.iloc[i-1]; price=bar.close
        own=[z for z in zones if z["side"]==("bullish" if bias==1 else "bearish") and bar.low<=z["high"] and bar.high>=z["low"] and (price>z["high"] if bias==1 else price<z["low"])]
        opposing=[z["low"] if bias==1 else z["high"] for z in zones if z["side"]==("bearish" if bias==1 else "bullish") and (z["low"]>price if bias==1 else z["high"]<price)]
        if own and opposing and bias:
            z=min(own,key=lambda z:abs(price-(z["low"]+z["high"])/2))
            stop=min(z["low"],bar.low)-.01 if bias==1 else max(z["high"],bar.high)+.01
            target=min(opposing) if bias==1 else max(opposing)
            plans.append((bias,stop,target))
        else:
            plans.append(None)
    return plans

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--data",default="market_data/gold_validation/XAUUSD_M1.csv")
    p.add_argument("--specs",default="broker_specs.json")
    p.add_argument("--out",default="gold_v7_report.json")
    a=p.parse_args()
    d=pd.read_csv(a.data)
    d["timestamp"]=pd.to_datetime(d.timestamp,utc=True)
    d=d.sort_values("timestamp").set_index("timestamp")
    v=d[["open","high","low","close","spread"]]
    if d.index.has_duplicates or not np.isfinite(v.to_numpy()).all() or (v.spread<0).any() or (v.low<=0).any() or (v.high<v[["open","close","low"]].max(axis=1)).any() or (v.low>v[["open","close"]].min(axis=1)).any():
        raise ValueError("Invalid candle data")
    specs=json.loads(Path(a.specs).read_text(encoding="utf-8-sig"))["XAUUSD"]
    candidates,atr=signals(d); results={}; research={}
    context=build_context(d,Path(a.data).parent)
    for name,sig in candidates.items():
        for rr in (1.5,2.0):
            key=f"{name}_{rr}R"
            print("Research:",key,flush=True)
            r=replay(d,sig,atr.to_numpy(),specs,500,True,rr,context)
            results[key]=r
            research[key]=[(x["entry_time"],x["time"],x["net_R"]) for x in r["trades"]]
    selection=select_model(research,"2026-10-01 00:00:00+00:00","2026-11-01 00:00:00+00:00")
    for name,sig in candidates.items():
        for rr in (1.5,2.0):
            for balance in (500,1000):
                key=f"{name}_{rr}R_broker_{balance}"
                print("Broker sizing:",key,flush=True)
                results[key]=replay(d,sig,atr.to_numpy(),specs,balance,False,rr,context)
    report=dict(models=results,selection=selection,target_balance=5000,execution_ready=False)
    Path(a.out).write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({"selection":selection,"models":{k:{x:y for x,y in v.items() if x!="trades"} for k,v in results.items()}},indent=2))
if __name__=="__main__":
    main()
