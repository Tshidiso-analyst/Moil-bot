"""Offline directional learning experiment, not an execution authorization."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import classification_report, balanced_accuracy_score
from backtesting.two_market_replay import _bars

def dataset(directory):
    f=_bars(pd.read_csv(Path(directory)/"XAUUSD_M1.csv"))
    spread=pd.to_numeric(f.spread,errors="raise")*.001
    if not np.isfinite(spread).all() or (spread<=0).any():
        raise ValueError("Invalid spreads")
    x=pd.DataFrame(index=f.index)
    for n in (1,3,5,15,30):
        x[f"return_{n}"]=f.close.pct_change(n)
    x["range"]= (f.high-f.low)/f.close
    x["body"]=(f.close-f.open)/f.close
    x["spread"]=spread/f.close
    x["volatility"]=x.return_1.rolling(20).std()
    x["trend"]=(f.close-f.close.rolling(20).mean())/f.close
    x["hour"]=f.timestamp.dt.hour
    for tf,minutes in (("M5",5),("M15",15),("H1",60)):
        h=_bars(pd.read_csv(Path(directory)/f"XAUUSD_{tf}.csv"))
        h=pd.DataFrame({"available":h.timestamp+pd.Timedelta(minutes=minutes),tf:h.close.pct_change(9)})
        q=pd.merge_asof(pd.DataFrame({"decision":f.timestamp+pd.Timedelta(minutes=1)}),h,left_on="decision",right_on="available",tolerance=pd.Timedelta(minutes=minutes))
        x[tf]=q[tf]
    # Predict next five minutes from the completed current candle.
    future=f.close.shift(-5)
    cost=spread+.02
    delta=future-f.close
    x["label"]=np.select([delta>cost,delta<-cost],["bullish","bearish"],default="neutral")
    x["time"]=f.timestamp
    x["label_end"]=f.timestamp.shift(-5)+pd.Timedelta(minutes=1)
    contiguous=f.timestamp.diff().eq(pd.Timedelta(minutes=1)).rolling(30).sum().eq(30)
    return x.loc[contiguous & (f.timestamp.shift(-5)-f.timestamp==pd.Timedelta(minutes=5))].dropna()

def run(directory):
    d=dataset(directory)
    a=pd.Timestamp("2026-10-01",tz="UTC")
    b=pd.Timestamp("2026-11-01",tz="UTC")
    train=d[d.label_end<a]
    valid=d[(d.time>=a)&(d.label_end<b)]
    test=d[d.time>=b]
    features=[c for c in d if c not in ("time","label_end","label")]
    if min(map(len,(train,valid,test)))<100 or train.label.nunique()<3:
        raise ValueError("Insufficient chronological data")
    candidates=[]
    for depth in (4,8,12):
        model=RandomForestClassifier(n_estimators=100,max_depth=depth,min_samples_leaf=50,class_weight="balanced",random_state=42,n_jobs=-1)
        model.fit(train[features],train.label)
        score=balanced_accuracy_score(valid.label,model.predict(valid[features]))
        candidates.append((score,depth,model))
    score,depth,model=max(candidates,key=lambda t:t[0])
    pred=model.predict(test[features])
    majority=train.label.mode().iloc[0]
    return dict(rows=dict(train=len(train),validation=len(valid),test=len(test)),selected_depth=depth,validation_balanced_accuracy=score,test_balanced_accuracy=balanced_accuracy_score(test.label,pred),majority_baseline=balanced_accuracy_score(test.label,[majority]*len(test)),test_report=classification_report(test.label,pred,labels=["bullish","bearish","neutral"],output_dict=True,zero_division=0),feature_importance=dict(zip(features,map(float,model.feature_importances_))),note="Five-minute direction classification only; not trade profitability, no orders, no automatic deployment.")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="market_data/scalping")
    p.add_argument("--out",default="scalping_learning_report.json")
    a=p.parse_args()
    result=run(a.directory)
    Path(a.out).write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2))
if __name__=="__main__":
    main()
