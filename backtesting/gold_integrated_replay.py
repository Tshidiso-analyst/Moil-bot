"""Offline research, never sends orders. Uses separate broker candles with conservative completion times."""
import argparse,json
from pathlib import Path
import pandas as pd
from strategy.gold_context import analyse_gold
from strategy.gold_trade_management import Position, advance
from backtesting.gold_model_selection import select_model

def run(path, specs, balance=500., virtual=True, managed=True, timeframe='M5'):
    d=pd.read_csv(path)
    d["timestamp"]=pd.to_datetime(d.timestamp,utc=True)
    d=d.sort_values("timestamp").set_index("timestamp")
    if d.index.has_duplicates:
        raise ValueError("Duplicate timestamps")
    rules={"W1":"7D","D1":"1D","H4":"4h","H1":"1h","M15":"15min","M5":"5min","M1":"1min"}
    frames={}
    for tf,rule in rules.items():
        f=pd.read_csv(Path(path).parent / f"XAUUSD_{tf}.csv")
        f["timestamp"]=pd.to_datetime(f.timestamp,utc=True)
        f=f.sort_values("timestamp").set_index("timestamp")
        if f.index.has_duplicates or len(f)<20:
            raise ValueError(f"Invalid or insufficient {tf} history")
        f.index=f.index+pd.Timedelta(rule)
        frames[tf]=f
    evaluated=0
    warmup_skips=0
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
            p,lot,opened,initial_risk,total=pos
            off=spread if p.side<0 else 0
            q,events=advance(p,r.open+off,r.high+off,r.low+off,r.close+off) if managed and (virtual or lot>=.02) else advance(p,r.open+off,r.high+off,r.low+off,r.close+off)
            if not managed or (not virtual and lot<.02):
                if any(e[0]=="partial" for e in events):
                    q,events=p,[]
            if q is not None and (t-opened).total_seconds()>=3600:
                events.append(("timeout",r.close+off,q.remaining)); q=None
            for _,price,fraction in events:
                pnl=(p.side*(price-p.entry)-slip)*factor*lot*fraction-2*fee*lot*fraction
                balance+=pnl; total+=pnl
                peak=max(peak,balance); dd=max(dd,100*(peak-balance)/peak)
            if q is None:
                streak=streak+1 if total<0 else 0; worst=max(worst,streak)
                trades.append(dict(entry_time=str(opened),time=str(t+pd.Timedelta(minutes=1)),pnl=total,balance=balance,lot=lot,net_R=total/initial_risk))
                pos=None
            else:
                pos=(q,lot,opened,initial_risk,total)
            continue
        if i<300 or (timeframe=="M5" and t.minute%5) or entries>=10 or balance<=day_start*.95 or balance<=0:
            continue
        if not (8<=ny.hour<16 or 8<=t.tz_convert("Europe/London").hour<16):
            continue
        if t-d.index[i-1]!=pd.Timedelta(minutes=1):
            continue
        datasets={tf:f.loc[:t].tail(100) for tf,f in frames.items()}
        if any(len(f)<20 for f in datasets.values()):
            warmup_skips+=1
            continue
        evaluated+=1
        report=analyse_gold("XAUUSD",datasets)
        candidate=report["entry_candidates"][timeframe]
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
        p=Position(side,entry,stop,stop,target)
        entries+=1
        off=spread if side<0 else 0
        q,events=advance(p,r.open+off,r.high+off,r.low+off,r.close+off)
        if not managed or (not virtual and lot<.02):
            if any(e[0]=="partial" for e in events):
                q,events=p,[]
        total=sum((side*(price-entry)-slip)*factor*lot*fraction-2*fee*lot*fraction for _,price,fraction in events)
        balance+=total; peak=max(peak,balance); dd=max(dd,100*(peak-balance)/peak)
        if q is None:
            streak=streak+1 if total<0 else 0; worst=max(worst,streak)
            trades.append(dict(entry_time=str(t),time=str(t+pd.Timedelta(minutes=1)),pnl=total,balance=balance,lot=lot,net_R=total/(risk*lot)))
        else:
            pos=(q,lot,t,risk*lot,total)
    gains=sum(max(0,x["pnl"]) for x in trades); losses=sum(max(0,-x["pnl"]) for x in trades)
    return dict(status="research_only",evaluated=evaluated,warmup_skips=warmup_skips,virtual=virtual,starting_balance=start,ending_realized_balance=balance,signals=signals,closed=len(trades),win_rate=sum(x["pnl"]>0 for x in trades)/len(trades) if trades else None,profit_factor=gains/losses if losses else None,max_closed_drawdown_pct=dd,max_consecutive_losses=worst,rejected=rejected,open_at_end=pos is not None,trades=trades)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--data",default="market_data/gold_validation/XAUUSD_M1.csv")
    p.add_argument("--specs",default="broker_specs.json")
    p.add_argument("--out",default="gold_integrated_report.json")
    p.add_argument("--validation-start",required=True)
    p.add_argument("--test-start",required=True)
    a=p.parse_args()
    specs=json.loads(Path(a.specs).read_text(encoding="utf-8-sig"))["XAUUSD"]
    results={f"{tf}_{mode}":run(a.data,specs,500.,True,mode=="managed",tf) for tf in ("M1","M5") for mode in ("managed","fixed")}
    models={k:[(x["entry_time"],x["time"],x["net_R"]) for x in v["trades"]] for k,v in results.items()}
    selection=select_model(models,str(pd.to_datetime(a.validation_start,utc=True)),str(pd.to_datetime(a.test_start,utc=True)))
    results={"models":results,"selection":selection,"execution_ready":False}
    Path(a.out).write_text(json.dumps(results,indent=2))
    print(json.dumps({"selection":selection,"models":{k:{x:y for x,y in v.items() if x!="trades"} for k,v in results["models"].items()}},indent=2))
if __name__=="__main__":
    main()
