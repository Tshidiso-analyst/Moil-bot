"""Recurring offline research. Never deploys models or submits orders."""
import argparse
import hashlib
import json
import time
from pathlib import Path
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import balanced_accuracy_score
from backtesting.scalping_learning import dataset

def cycle(directory, output):
    d=dataset(directory).sort_values("time")
    end=d.label_end.max()
    validation_start=end-pd.Timedelta(days=28)
    test_start=end-pd.Timedelta(days=14)
    train=d[d.label_end<validation_start]
    valid=d[(d.time>=validation_start)&(d.label_end<test_start)]
    test=d[d.time>=test_start]
    if any(len(s)<100 or s.label.nunique()!=3 for s in (train,valid,test)):
        raise ValueError("Insufficient data or class coverage")
    features=[c for c in d if c not in ("time","label_end","label")]
    fingerprint=hashlib.sha256(pd.util.hash_pandas_object(d,index=False).values.tobytes()).hexdigest()
    output=Path(output)
    history=json.loads(output.read_text()) if output.exists() else []
    if any(r["fingerprint"]==fingerprint for r in history):
        return {"status":"unchanged data; skipped"}
    if history and end<=pd.Timestamp(history[-1]["data_end"]):
        return {"status":"no newer observations; skipped"}
    candidates=[]
    for depth in (4,8,12):
        model=RandomForestClassifier(n_estimators=100,max_depth=depth,min_samples_leaf=50,class_weight="balanced",random_state=42,n_jobs=-1)
        model.fit(train[features],train.label)
        candidates.append((balanced_accuracy_score(valid.label,model.predict(valid[features])),depth,model))
    score,depth,model=max(candidates,key=lambda x:x[0])
    report=dict(fingerprint=fingerprint,data_end=end.isoformat(),rows=[len(train),len(valid),len(test)],depth=depth,validation_balanced_accuracy=score,test_balanced_accuracy=balanced_accuracy_score(test.label,model.predict(test[features])),status="research_only",note="Rolling holdouts may overlap prior cycles; no promotion or profitability claim.")
    history.append(report)
    tmp=output.with_suffix(".tmp")
    tmp.write_text(json.dumps(history,indent=2),encoding="utf-8")
    tmp.replace(output)
    return report

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="market_data/scalping")
    p.add_argument("--out",default="learning_history.json")
    p.add_argument("--watch",action="store_true")
    p.add_argument("--interval",type=int,default=3600)
    a=p.parse_args()
    if a.interval<60: p.error("Interval must be at least 60 seconds")
    while True:
        try:
            print(json.dumps(cycle(a.directory,a.out),indent=2),flush=True)
        except Exception as exc:
            if not a.watch: raise
            print(f"Learning cycle failed: {exc}",flush=True)
        if not a.watch: break
        time.sleep(a.interval)

if __name__=="__main__":
    main()
