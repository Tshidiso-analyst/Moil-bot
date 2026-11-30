"""Combined gold setup research, not a portfolio simulation or execution module."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from backtesting.two_market_replay import _bars

def run(directory, balance=500, factor=1744, lot=.01, commission=0):
    if not all(np.isfinite(v) for v in (balance,factor,lot,commission)) or min(balance,factor,lot)<=0 or commission<0:
        raise ValueError("Invalid research assumptions")
    f=_bars(pd.read_csv(Path(directory)/"XAUUSD_M1.csv")).reset_index(drop=True)
    s=pd.to_numeric(f.spread,errors="raise")*.001
    if not np.isfinite(s).all() or (s<=0).any():
        raise ValueError("Invalid spreads")
    atr=(f.high-f.low).rolling(20).mean()
    hi=f.high.shift().rolling(20).max()
    lo=f.low.shift().rolling(20).min()
    continuous=f.timestamp.diff().eq(pd.Timedelta(minutes=1)).rolling(30).sum().eq(30)
    decision=f.timestamp+pd.Timedelta(minutes=1)
    london=decision.dt.tz_convert("Europe/London").dt.hour
    ny=decision.dt.tz_convert("America/New_York").dt.hour
    active_session=london.between(8,15)|ny.between(8,15)
    a=pd.Timestamp("2026-10-01",tz="UTC")
    b=pd.Timestamp("2026-11-01",tz="UTC")
    bias={}
    for tf,m in (("M5",5),("M15",15),("H1",60)):
        h=_bars(pd.read_csv(Path(directory)/f"XAUUSD_{tf}.csv"))
        q=pd.DataFrame({"available":h.timestamp+pd.Timedelta(minutes=m),"trend":h.close.diff(9)})
        bias[tf]=pd.merge_asof(pd.DataFrame({"decision":decision}),q,left_on="decision",right_on="available",tolerance=pd.Timedelta(minutes=m)).trend
    results=[]
    for side in (1,-1):
        sweep=(f.low<lo)&(f.close>lo) if side==1 else (f.high>hi)&(f.close<hi)
        # Sequential proxies: sweep, displacement beyond sweep candle, gap, retest.
        shift=(f.close>f.high.shift()) if side==1 else (f.close<f.low.shift())
        gap=(f.low>f.high.shift(2)) if side==1 else (f.high<f.low.shift(2))
        formed=sweep.shift(2,fill_value=False)&shift.shift(1,fill_value=False)&gap
        upper=f.low if side==1 else f.low.shift(2)
        lower=f.high.shift(2) if side==1 else f.high
        retest=formed.shift(1,fill_value=False)&(f.low<=upper.shift())&(f.high>=lower.shift())
        reclaim=(f.close>=upper.shift()) if side==1 else (f.close<=lower.shift())
        aligned=(side*bias["M15"]>0)&(side*bias["H1"]>0)
        signals={
            "sequence":retest&reclaim,
            "aligned_sequence":retest&reclaim&aligned,
            "aligned_sweep_shift":sweep.shift(1,fill_value=False)&shift&aligned,
            "aligned_fvg_retest":gap.shift(1,fill_value=False)&(f.low<=upper.shift())&(f.high>=lower.shift())&reclaim&aligned,
        }
        entry=f.open.shift(-1)+(s+.01 if side==1 else -.01)
        for multiple in (.5,1,1.5):
            dist=(atr*multiple).clip(lower=.05)
            stop=entry-side*dist
            planned=(dist+.01)*factor*lot+commission
            for rr in (.5,1,1.5,2,3):
                target=entry+side*dist*rr
                alive=np.ones(len(f),dtype=bool)
                realized=np.full(len(f),np.nan)
                for k in range(1,31):
                    spread=s.shift(-k) if side==-1 else 0
                    op=f.open.shift(-k)+spread
                    high=f.high.shift(-k)+spread
                    low=f.low.shift(-k)+spread
                    hit_stop=(low<=stop) if side==1 else (high>=stop)
                    hit_target=(high>=target) if side==1 else (low<=target)
                    stop_fill=np.minimum(op,stop) if side==1 else np.maximum(op,stop)
                    loss=alive & hit_stop.to_numpy()
                    win=alive & ~loss & hit_target.to_numpy()
                    realized[loss]=(side*(stop_fill-entry)-.01).to_numpy()[loss]
                    realized[win]=(dist*rr-.01).to_numpy()[win]
                    alive &= ~(loss|win)
                    if k not in (1,3,5,10,15,30):
                        continue
                    close=f.close.shift(-k)+spread
                    pnl=np.where(alive,(side*(close-entry)-.01).to_numpy(),realized)*factor*lot-commission
                    end=f.timestamp.shift(-k)+pd.Timedelta(minutes=1)
                    base=continuous & active_session & (f.timestamp.shift(-k)-f.timestamp==pd.Timedelta(minutes=k)) & (dist>s+.02) & np.isfinite(pnl)
                    for name,signal in signals.items():
                        mask=base & signal
                        def stats(period):
                            idx=(mask & period).to_numpy()
                            p=pnl[idx]
                            feasible=idx & (planned<=balance*.01).to_numpy()
                            return {"count":int(idx.sum()),"mean_zar":float(p.mean()) if len(p) else None,"win_rate":float((p>0).mean()) if len(p) else None,"risk_eligible":int(feasible.sum()),"eligible_mean_zar":float(pnl[feasible].mean()) if feasible.any() else None,"mean_required_balance":float(planned.to_numpy()[idx].mean()*100) if len(p) else None}
                        results.append({"strategy":name,"side":"buy" if side==1 else "sell","minutes":k,"reward_risk":rr,"stop_range_multiple":multiple,"train":stats(end<a),"validation":stats((f.timestamp>=a)&(end<b)),"test":stats(f.timestamp>=b)})
    # Select only on development and validation, never test.
    qualified=[r for r in results if r["train"]["count"]>=100 and r["validation"]["count"]>=100 and r["train"]["mean_zar"]>0 and r["validation"]["mean_zar"]>0]
    qualified.sort(key=lambda r:r["validation"]["mean_zar"],reverse=True)
    return {"status":"research_only","configurations":len(results),"qualified":len(qualified),"top_validation_candidates":qualified[:10],"any_risk_eligible":any(r["test"]["risk_eligible"] for r in results),"assumptions":{"balance":balance,"lot":lot,"zar_per_price_unit_per_lot":factor,"round_trip_commission_zar":commission,"slippage_price_each_side":.01},"note":"Overlapping independent hypothetical trades; no portfolio P&L or drawdown. Historical spread approximation, fixed FX, no margin/news, stop-first ambiguous bars. Previously inspected test period, no deployment. Structure and FVG sequence are simplified proxies, not full ICT rules.","results":results}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="market_data/scalping")
    p.add_argument("--out",default="adaptive_v4_report.json")
    p.add_argument("--balance",type=float,default=500)
    p.add_argument("--factor",type=float,default=1744)
    p.add_argument("--lot",type=float,default=.01)
    p.add_argument("--commission",type=float,default=0)
    a=p.parse_args()
    report=run(a.directory,a.balance,a.factor,a.lot,a.commission)
    Path(a.out).write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},indent=2))
if __name__=="__main__":
    main()
