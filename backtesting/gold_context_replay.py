"""Offline research, never sends orders. Resampled UTC bars are approximations."""
import argparse,json
from pathlib import Path
import pandas as pd
from strategy.gold_context import analyse_gold

def run(path, specs, balance=500., virtual=True):
    d=pd.read_csv(path)
    d["timestamp"]=pd.to_datetime(d.timestamp,utc=True)
    d=d.sort_values("timestamp").set_index("timestamp")
    if d.index.has_duplicates:
        raise ValueError("Duplicate timestamps")
    cols=["open","high","low","close"]
    rules={"W1":"7D","D1":"1D","H4":"4h","H1":"1h","M15":"15min","M5":"5min","M1":"1min"}
    frames={}
    for tf,rule in rules.items():
        f=d.resample(rule,origin="epoch",label="right",closed="left").agg(dict(open="first",high="max",low="min",close="last")).dropna()
        frames[tf]=f
    factor=float(specs["zar_per_price_unit_per_lot"])
    fee=float(specs["commission_zar_per_lot_per_side"])
    slip=max(.01,float(specs["slippage"]))
    start=balance; peak=balance; dd=0.; trades=[]; rejected={}; pos=None; signals=0
    day=None; day_start=balance; entries=0; streak=0; worst=0
    def reject(key):
        rejected[key]=rejected.get(key,0)+1
    for i,(t,r) in enumerate(d.iterrows()):
        ny=t.tz_convert("America/New_York")
        if ny.date()!=day:
            day=ny.date(); day_start=balance; entries=0
        spread=float(r.spread)*.001
        if pos:
            side,entry,stop,target,lot,opened=pos
            off=spread if side<0 else 0
            stopped=r.low+off<=stop if side>0 else r.high+off>=stop
            won=r.high+off>=target if side>0 else r.low+off<=target
            if stopped or won or (t-opened).total_seconds()>=3600:
                price=(min(stop,r.open+off) if side>0 else max(stop,r.open+off)) if stopped else target if won else r.close+off
                pnl=(side*(price-entry)-slip)*factor*lot-2*fee*lot
                balance+=pnl; peak=max(peak,balance); dd=max(dd,100*(peak-balance)/peak)
                streak=streak+1 if pnl<0 else 0; worst=max(worst,streak)
                trades.append(dict(time=str(t),pnl=pnl,balance=balance,lot=lot))
                pos=None
            continue
        if i<300 or t.minute%5 or entries>=10 or balance<=day_start*.95 or balance<=0:
            continue
        if not (8<=ny.hour<16 or 8<=t.tz_convert("Europe/London").hour<16):
            continue
        if t-d.index[i-1]!=pd.Timedelta(minutes=1):
            continue
        datasets={tf:f.loc[:t].tail(100) for tf,f in frames.items()}
        if any(len(f)<20 for f in datasets.values()):
            continue
        report=analyse_gold("XAUUSD",datasets)
        candidate=report["entry_candidates"]["M5"]
        if not candidate:
            continue
        signals+=1
        side=1 if candidate["side"]=="buy" else -1
        scenario=next(s for s in report["scenarios"] if s["aligned"])
        target=scenario["potential_target"]
        prev=float(d.iloc[i-1].spread)*.001
        entry=float(r.open)+ (prev if side>0 else 0)+side*slip
        stop=candidate["stop"]-.001 if side>0 else candidate["stop"]+prev+.001
        dist=side*(entry-stop)
        if dist<=prev+.02 or target is None or side*(target-entry)<2*dist:
            reject("invalid_stop_or_liquidity_target"); continue
        risk=(dist+slip)*factor+2*fee
        lot=balance*.01/risk if virtual else next((v for v in (.02,.01) if v<=float(specs["max_lot"]) and risk*v<=balance*.01),None)
        if lot is None:
            reject("broker_minimum_risk"); continue
        # Conservative entry-bar resolution, stop before target.
        off=spread if side<0 else 0
        stopped=r.low+off<=stop if side>0 else r.high+off>=stop
        won=r.high+off>=target if side>0 else r.low+off<=target
        entries+=1
        if stopped or won:
            price=stop if stopped else target
            pnl=(side*(price-entry)-slip)*factor*lot-2*fee*lot
            balance+=pnl; peak=max(peak,balance); dd=max(dd,100*(peak-balance)/peak)
            streak=streak+1 if pnl<0 else 0; worst=max(worst,streak)
            trades.append(dict(time=str(t),pnl=pnl,balance=balance,lot=lot))
        else:
            pos=(side,entry,stop,target,lot,t)
    gains=sum(max(0,x["pnl"]) for x in trades); losses=sum(max(0,-x["pnl"]) for x in trades)
    return dict(status="research_only",virtual=virtual,starting_balance=start,ending_realized_balance=balance,signals=signals,closed=len(trades),win_rate=sum(x["pnl"]>0 for x in trades)/len(trades) if trades else None,profit_factor=gains/losses if losses else None,max_closed_drawdown_pct=dd,max_consecutive_losses=worst,rejected=rejected,open_at_end=pos is not None,trades=trades)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--data",default="market_data/scalping/XAUUSD_M1.csv")
    p.add_argument("--specs",default="broker_specs.json")
    p.add_argument("--out",default="gold_context_replay.json")
    a=p.parse_args()
    specs=json.loads(Path(a.specs).read_text(encoding="utf-8-sig"))["XAUUSD"]
    results=[run(a.data,specs,500.,v) for v in (True,False)]
    Path(a.out).write_text(json.dumps(results,indent=2))
    print(json.dumps([{k:v for k,v in r.items() if k!="trades"} for r in results],indent=2))
if __name__=="__main__":
    main()
