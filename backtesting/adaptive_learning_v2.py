"""Experimental gold setup outcome learning. No MT5 orders or model deployment."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
import joblib
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import balanced_accuracy_score
from backtesting.two_market_replay import _bars

def dataset(directory):
    f=_bars(pd.read_csv(Path(directory)/"XAUUSD_M1.csv")).reset_index(drop=True)
    spread=pd.to_numeric(f.spread,errors="raise")*.001
    if not np.isfinite(spread).all() or (spread<=0).any():
        raise ValueError("Invalid spread")
    atr=(f.high-f.low).rolling(20).mean()
    hi=f.high.shift().rolling(20).max()
    lo=f.low.shift().rolling(20).min()
    x=pd.DataFrame(index=f.index)
    x["range_atr"]=(f.high-f.low)/atr
    x["body_atr"]=(f.close-f.open)/atr
    x["spread_atr"]=spread/atr
    x["premium_discount"]=(f.close-lo)/(hi-lo)
    x["break_up"]=(f.close>hi).astype(int)
    x["break_down"]=(f.close<lo).astype(int)
    x["sweep_low"]=((f.low<lo)&(f.close>lo)).astype(int)
    x["sweep_high"]=((f.high>hi)&(f.close<hi)).astype(int)
    x["fvg_up"]=(f.low-f.high.shift(2)).clip(lower=0)/atr
    x["fvg_down"]=(f.low.shift(2)-f.high).clip(lower=0)/atr
    for n in (3,10,30):
        x[f"return_{n}"]=f.close.pct_change(n)
    decision=f.timestamp+pd.Timedelta(minutes=1)
    london=decision.dt.tz_convert("Europe/London").dt.hour
    ny=decision.dt.tz_convert("America/New_York").dt.hour
    x["london"]=((london>=8)&(london<16)).astype(int)
    x["new_york"]=((ny>=8)&(ny<16)).astype(int)
    x["asia"]=(decision.dt.tz_convert("Asia/Tokyo").dt.hour.between(9,16)).astype(int)
    for name,m in (("M5",5),("M15",15),("H1",60)):
        h=_bars(pd.read_csv(Path(directory)/f"XAUUSD_{name}.csv"))
        q=pd.DataFrame({"available":h.timestamp+pd.Timedelta(minutes=m),name:h.close.pct_change(9)})
        x[name]=pd.merge_asof(pd.DataFrame({"decision":decision}),q,left_on="decision",right_on="available",tolerance=pd.Timedelta(minutes=m))[name]
    contiguous=f.timestamp.diff().eq(pd.Timedelta(minutes=1)).rolling(30).sum().eq(30)
    future_ok=f.timestamp.shift(-10)-f.timestamp==pd.Timedelta(minutes=10)
    frames=[]
    for side in (1,-1):
        z=x.copy()
        z["side"]=side
        # Entry at next bid open, with last known spread and adverse slippage.
        entry=f.open.shift(-1)+(spread+.01 if side==1 else -.01)
        distance=atr.clip(lower=.05)
        # Conservative fixed-size feasibility screen using historical research assumptions.
        risk=distance*1744*.01
        eligible=contiguous & future_ok & (distance>spread+.02)
        z["risk_eligible"]=(risk<=5) & (distance>spread+.02)
        stop=entry-side*distance
        target=entry+side*distance*2
        outcome=np.zeros(len(f),dtype=int)
        active=np.ones(len(f),dtype=bool)
        for k in range(1,11):
            # Bid OHLC; short exits use observed bar spread approximation.
            high=f.high.shift(-k)+(spread.shift(-k) if side==-1 else 0)
            low=f.low.shift(-k)+(spread.shift(-k) if side==-1 else 0)
            loss=(low<=stop+.01) if side==1 else (high>=stop-.01)
            win=(high>=target+.01) if side==1 else (low<=target-.01)
            outcome[active & loss]=-1
            outcome[active & ~loss & win]=1
            active &= ~(loss|win).to_numpy()
        z["label"]=(outcome==1).astype(int)
        z["time"]=f.timestamp
        z["label_end"]=f.timestamp.shift(-10)+pd.Timedelta(minutes=1)
        frames.append(z.loc[eligible])
    return pd.concat(frames).replace([np.inf,-np.inf],np.nan).dropna().sort_values("time")

def run(directory,output):
    d=dataset(directory)
    a=pd.Timestamp("2026-10-01",tz="UTC")
    b=pd.Timestamp("2026-11-01",tz="UTC")
    train=d[d.label_end<a]
    valid=d[(d.time>=a)&(d.label_end<b)]
    test=d[d.time>=b]
    features=[c for c in d if c not in ("time","label_end","label","risk_eligible")]
    if any(len(s)<100 or s.label.nunique()!=2 for s in (train,valid,test)):
        return {"status":"insufficient_research_examples","rows":[len(train),len(valid),len(test)],"note":"No model saved; insufficient research examples."}
    candidates=[]
    for depth in (4,8,12):
        model=RandomForestClassifier(n_estimators=100,max_depth=depth,min_samples_leaf=30,class_weight="balanced",random_state=42,n_jobs=-1)
        model.fit(train[features],train.label)
        candidates.append((balanced_accuracy_score(valid.label,model.predict(valid[features])),depth,model))
    score,depth,model=max(candidates,key=lambda t:t[0])
    prob=model.predict_proba(test[features])[:,1]
    chosen=prob>=.7
    output=Path(output)
    output.mkdir(parents=True,exist_ok=True)
    joblib.dump({"model":model,"features":features,"status":"research_only"},output/"candidate.joblib")
    report={"status":"research_only","rows":[len(train),len(valid),len(test)],"depth":depth,"validation_balanced_accuracy":score,"test_balanced_accuracy":balanced_accuracy_score(test.label,model.predict(test[features])),"test_target_rate":float(test.label.mean()),"high_score_count":int(chosen.sum()),"risk_eligible_rows":[int(s.risk_eligible.sum()) for s in (train,valid,test)],"high_score_risk_eligible_count":int((chosen & test.risk_eligible.to_numpy()).sum()),"high_score_target_rate":float(test.label[chosen].mean()) if chosen.any() else None,"feature_importance":dict(zip(features,map(float,model.feature_importances_))),"note":"Independent hypothetical setups, not portfolio backtest. Learning is independent of capital; separate approximate R500 risk eligibility diagnostic at .01 lots, approximate spread/slippage, no commission, margin or news. Scores not calibrated. Test period previously used for other research. No orders or promotion."}
    (output/"report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    return report

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="market_data/scalping")
    p.add_argument("--out",default="adaptive_v2_research")
    a=p.parse_args()
    print(json.dumps(run(a.directory,a.out),indent=2))
if __name__=="__main__":
    main()
