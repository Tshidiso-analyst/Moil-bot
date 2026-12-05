"""V8 structure-managed gold research; no order routing."""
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

def structure_events(d, minutes=1):
    """Strict 2-left/2-right M1 swings, known only on confirmation close.
    A BOS consumes its swing; the intervening swing is a protected level.
    """
    high, low, close = (d[k].to_numpy(dtype=float) for k in ("high","low","close"))
    events = np.zeros(len(d), dtype=int)
    protected = np.full(len(d), np.nan)
    last_high = last_low = None
    for i in range(4, len(d)):
        if d.index[i]-d.index[i-4] == pd.Timedelta(minutes=4*minutes):
            j=i-2
            if high[j]>max(high[i-4:j].max(),high[j+1:i+1].max()):
                last_high=(j,high[j])
            if low[j]<min(low[i-4:j].min(),low[j+1:i+1].min()):
                last_low=(j,low[j])
        if last_high and close[i]>last_high[1]:
            events[i]=1
            if last_low and last_low[0]>last_high[0]:
                protected[i]=last_low[1]
            last_high=None
        elif last_low and close[i]<last_low[1]:
            events[i]=-1
            if last_high and last_high[0]>last_low[0]:
                protected[i]=last_high[1]
            last_low=None
    return events, protected


def replay(d, sig, atr, specs, balance, virtual, rr, context, structure=None):
    factor=float(specs["zar_per_price_unit_per_lot"])
    fee=float(specs["commission_zar_per_lot_per_side"])
    slip=max(.01,float(specs["slippage"]))
    minimum=float(specs["min_lot"]); step=float(specs["lot_step"]); maximum=float(specs["max_lot"])
    if not all(np.isfinite(x) and x>0 for x in (factor,minimum,step,maximum,balance,rr)) or not np.isfinite(fee) or fee<0 or not np.isfinite(float(specs["slippage"])) or float(specs["slippage"])<0 or maximum<minimum:
        raise ValueError("Invalid broker specifications")
    start=balance; peak=balance; dd=0.; equity_peak=balance; equity_dd=0.
    trades=[]; rejects={}; pos=None; day=None; entries=0; day_start=balance
    exit_counts={}
    def reject(k): rejects[k]=rejects.get(k,0)+1
    events,protected=structure if structure is not None else structure_events(d)
    plans,zone_book=context
    times=d.index; values=d[["open","high","low","close","spread"]].to_numpy()
    for i in range(1,len(d)):
        t=times[i]; o,h,l,c,sp=values[i]; sp*=.001
        prev=values[i-1,4]*.001
        ny=t.tz_convert("America/New_York")
        if day!=ny.date(): day=ny.date(); entries=0; day_start=balance
        if pos is None and sig[i-1] and balance<5000:
            side=int(sig[i-1])
            if t-times[i-1]!=pd.Timedelta(minutes=1): reject("gap"); continue
            if not (8<=ny.hour<16 or 8<=t.tz_convert("Europe/London").hour<16): reject("session"); continue
            if entries>=10 or balance<=day_start*.95 or balance<=0: reject("daily_guard"); continue
            if not np.isfinite(atr[i-1]): reject("warmup"); continue
            entry=o+(prev if side>0 else 0)+side*slip
            plan=plans[i]
            if plan is None or plan[0]!=side:
                reject("no_aligned_zone_retest"); continue
            _,stop,target=plan
            if side<0:
                stop+=prev
                target+=prev
            dist=side*(entry-stop)
            risk_unit=(dist+slip)*factor+2*fee
            reward_unit=(side*(target-entry)-slip)*factor-2*fee
            if dist<=prev*2+.02 or reward_unit<rr*risk_unit:
                reject("structure_reward_or_stop"); continue
            budget=min(balance*.01,balance*.03,balance-day_start*.95)
            cap=min(.02,maximum,budget/risk_unit)
            lot=budget/risk_unit if virtual else np.floor((cap+1e-12)/step)*step
            if lot<=0 or (not virtual and lot<minimum) or lot*risk_unit>budget+1e-9:
                reject("minimum_lot_risk" if not virtual else "risk_budget"); continue
            pos=dict(side=side,entry=entry,stop=stop,initial_stop=stop,target=target,
                     initial_target=target,lot=lot,risk=risk_unit*lot,opened=t,
                     target_kind="supply_order_block" if side>0 else "demand_order_block",
                     pending_bos=False, trail_updates=0, target_updates=0)
            entries+=1
        if pos is None: continue
        side,entry,stop,target,lot,risk,opened=(pos[k] for k in ("side","entry","stop","target","lot","risk","opened"))
        # Zones are known at this bar's open. Only tighten a profitable target.
        if t>opened:
            previous_close=values[i-1,3]
            for z in zone_book[i]:
                if z["side"]!=("bearish" if side>0 else "bullish"):
                    continue
                level=z["low"] if side>0 else z["high"]
                if side*(level-previous_close)<=0:
                    continue
                level+=prev if side<0 else 0
                if (side*(level-entry)*factor>slip*factor+2*fee
                        and side*(level-target)<0 and side*(level-stop)>0):
                    target=level
                    pos["target"]=target
                    pos["target_updates"]+=1
        # Short exits require ask; historical spread is a bar-level proxy.
        off=sp if side<0 else 0
        op,high,low=o+off,h+off,l+off
        exit_price=None; reason=None; exit_time=t+pd.Timedelta(minutes=1)
        stop_reason="structural_trailing_stop" if pos["trail_updates"] else "protective_stop"
        # Gap orders and scheduled BOS exits are handled before intrabar touches.
        if side*(op-stop)<=0:
            exit_price=op; reason=stop_reason; exit_time=t
        elif side*(op-target)>=0:
            exit_price=target; reason=pos["target_kind"]; exit_time=t
        elif pos["pending_bos"]:
            exit_price=op; reason="opposing_break_of_structure"; exit_time=t
        elif (side>0 and low<=stop) or (side<0 and high>=stop):
            exit_price=stop; reason=stop_reason
        elif (side>0 and high>=target) or (side<0 and low<=target):
            exit_price=target; reason=pos["target_kind"]
        elif i==len(d)-1:
            exit_price=c+off; reason="end_of_history"
        if exit_price is not None:
            exit_time=max(exit_time,opened+pd.Timedelta(minutes=1))  # bar-resolution trade interval
            pnl=(side*(exit_price-entry)-slip)*factor*lot-2*fee*lot
            balance+=pnl; peak=max(peak,balance); dd=max(dd,100*(peak-balance)/peak)
            exit_counts[reason]=exit_counts.get(reason,0)+1
            trades.append(dict(entry_time=str(opened),time=str(exit_time),side="BUY" if side>0 else "SELL",
                entry=entry,exit=exit_price,initial_stop=pos["initial_stop"],final_stop=stop,
                initial_target=pos["initial_target"],final_target=target,lot=lot,planned_risk=risk,
                pnl=pnl,net_R=pnl/risk,reason=reason,holding_minutes=(exit_time-opened).total_seconds()/60,
                trail_updates=pos["trail_updates"],target_updates=pos["target_updates"]))
            pos=None
            equity=balance
        else:
            equity=balance+(side*(c+off-entry)-slip)*factor*lot-2*fee*lot
            # Decisions use this completed candle and become actionable next bar.
            if events[i]==-side:
                pos["pending_bos"]=True
            elif events[i]==side and np.isfinite(protected[i]):
                new_stop=protected[i]-side*.01+(sp if side<0 else 0)
                if side*(new_stop-stop)>0 and side*(c+off-new_stop)>0 and side*(target-new_stop)>0:
                    pos["stop"]=new_stop
                    pos["trail_updates"]+=1
        equity_peak=max(equity_peak,equity)
        equity_dd=max(equity_dd,100*(equity_peak-equity)/equity_peak)
    gains=sum(max(0,x["pnl"]) for x in trades); losses=sum(max(0,-x["pnl"]) for x in trades)
    return dict(starting_balance=start,ending_realized_balance=balance,closed=len(trades),
        win_rate=sum(x["pnl"]>0 for x in trades)/len(trades) if trades else None,
        profit_factor=gains/losses if losses else None,max_closed_drawdown_pct=dd,
        max_close_mark_drawdown_pct=equity_dd,rejected=rejects,trades=trades,virtual=virtual,
        exit_counts=exit_counts,max_holding_minutes=max((x["holding_minutes"] for x in trades),default=0),
        held_over_one_hour=sum(x["holding_minutes"]>60 for x in trades))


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
    cache={}; plans=[]; zone_book=[]
    for i,t in enumerate(d.index):
        if i==0:
            plans.append(None); zone_book.append([]); continue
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
        zone_book.append(zones)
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
    return plans,zone_book

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--data",default="market_data/gold_validation/XAUUSD_M1.csv")
    p.add_argument("--specs",default="broker_specs.json")
    p.add_argument("--out",default="gold_v8_report.json")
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
    structure=structure_events(d)
    for name,sig in candidates.items():
        for rr in (1.5,2.0):
            key=f"{name}_{rr}R"
            print("Research:",key,flush=True)
            r=replay(d,sig,atr.to_numpy(),specs,500,True,rr,context,structure)
            results[key]=r
            research[key]=[(x["entry_time"],x["time"],x["net_R"]) for x in r["trades"]]
    selection=select_model(research,"2026-10-01 00:00:00+00:00","2026-11-01 00:00:00+00:00")
    for name,sig in candidates.items():
        for rr in (1.5,2.0):
            for balance in (500,1000):
                key=f"{name}_{rr}R_broker_{balance}"
                print("Broker sizing:",key,flush=True)
                results[key]=replay(d,sig,atr.to_numpy(),specs,balance,False,rr,context,structure)
    report=dict(models=results,selection=selection,target_balance=5000,execution_ready=False,
        exit_policy="Opposing H1/M15 supply-demand order block, confirmed M1 BOS next open, or protective/structural stop; no fixed timeout.",
        limitations="Previously inspected history; bid OHLC, bar spread, fixed conversion/slippage; no swap, financing, news, margin or tick-level intrabar ordering. Stop first on ambiguous bars. Virtual sizes are not broker-executable. End-of-history liquidation is artificial.")
    Path(a.out).write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({"selection":selection,"models":{k:{x:y for x,y in v.items() if x!="trades"} for k,v in results.items()}},indent=2))
if __name__=="__main__":
    main()

