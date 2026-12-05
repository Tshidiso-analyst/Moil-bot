"""Predeclared structure-stop comparison and entry feasibility audit. No orders."""
import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from backtesting.gold_v9 import (MINUTE, load_bars, zone_context, scan_sequences,
                                  map_entries, map_structure, filter_news)
from backtesting.gold_v8 import replay
from backtesting.gold_model_selection import select_model


def retest_plans(m1, bars, plans, details):
    """Alternative invalidation: the confirmed rejection candle's extreme.

    The stop is not moved to fit a balance. Losing the rejection extreme
    invalidates this tighter entry thesis, not necessarily the whole HTF zone.
    """
    result = list(plans)
    for timestamp, p in details.items():
        i = m1.index.get_loc(pd.Timestamp(timestamp))
        if plans[i] is None:
            continue
        side, broad, target = plans[i]
        bar = bars.iloc[p["retest"]]
        stop = float(bar.low if side == 1 else bar.high) - side*.01
        if side*(stop-broad) > 0:
            result[i] = (side, stop, target)
    return result


def audit_entries(d, sig, plans, specs, rr=1.5):
    """Independent entry feasibility, not sequential portfolio performance."""
    factor = float(specs["zar_per_price_unit_per_lot"])
    slip = max(.01, float(specs["slippage"]))
    fee = float(specs["commission_zar_per_lot_per_side"])
    lot = float(specs["min_lot"])
    if not all(np.isfinite(x) and x > 0 for x in (factor, lot, rr)) or not np.isfinite(fee) or fee < 0:
        raise ValueError("Invalid cost assumptions")
    counts = Counter()
    rows = []
    for j in np.flatnonzero(sig):
        i = j+1
        if i >= len(d) or plans[i] is None:
            counts["missing_plan"] += 1
            continue
        t = d.index[i]
        side, stop, target = plans[i]
        if d.index[i]-d.index[j] != MINUTE:
            counts["gap"] += 1
            continue
        spread = float(d.spread.iloc[j])*.001
        entry = float(d.open.iloc[i]) + (spread if side > 0 else 0) + side*slip
        if side < 0:
            stop += spread
            target += spread
        dist = side*(entry-stop)
        risk = ((dist+slip)*factor+2*fee)*lot
        reward = ((side*(target-entry)-slip)*factor-2*fee)*lot
        session = (8 <= t.tz_convert("America/New_York").hour < 16 or
                   8 <= t.tz_convert("Europe/London").hour < 16)
        stop_ok = bool(dist > spread*2+.02)
        reward_ok = bool(risk > 0 and reward >= rr*risk)
        reason = ("session" if not session else "stop_direction" if dist <= 0
                  else "spread_guard" if not stop_ok else "reward_to_zone" if not reward_ok
                  else "geometry_pass")
        counts[reason] += 1
        for balance in (500, 1000):
            if reason == "geometry_pass":
                counts[f"risk_eligible_{balance}" if risk <= balance*.01 else f"minimum_lot_risk_{balance}"] += 1
        rows.append(dict(time=str(t),side=int(side),entry=entry,stop=stop,target=target,
                         spread=spread,stop_distance=dist,minimum_lot_risk_zar=risk,
                         net_reward_zar=reward,required_balance_zar=max(0,risk/.01),
                         reason=reason))
    return dict(counts=dict(counts), entries=rows)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--data",default="market_data/gold_validation/XAUUSD_M1.csv")
    p.add_argument("--specs",default="broker_specs.json")
    p.add_argument("--out",default="gold_v10_report.json")
    p.add_argument("--validation-start",default="2026-10-01")
    p.add_argument("--test-start",default="2026-11-01")
    p.add_argument("--calendar-db")
    a=p.parse_args()
    folder=Path(a.data).parent
    d=load_bars(a.data,spread=True)
    m5=load_bars(folder/"XAUUSD_M5.csv")
    frames=[(tf,m,load_bars(folder/f"XAUUSD_{tf}.csv")) for tf,m in (("H1",60),("M15",15))]
    specs=json.loads(Path(a.specs).read_text(encoding="utf-8-sig"))["XAUUSD"]
    print("Building completed HTF context...",flush=True)
    book,bias=zone_context(d.index,frames)
    m5=m5.loc[(m5.index>=d.index[0]-pd.Timedelta(hours=3))&(m5.index<=d.index[-1])]
    book5,bias5=zone_context(m5.index,frames)
    timeline=None
    if a.calendar_db:
        from market_data.forex_factory_calendar import Archive
        timeline=Archive(a.calendar_db).timeline((d.index[-1]+MINUTE).to_pydatetime())
    atr=pd.concat([d.high-d.low,(d.high-d.close.shift()).abs(),
                  (d.low-d.close.shift()).abs()],axis=1).max(axis=1).rolling(14).mean().to_numpy()
    models={}; diagnostics={}; candidates={}; virtual_candidates={}
    for tf,bars,zones,biases,minutes in (("M1",d,book,bias,1),("M5",m5,book5,bias5,5)):
        events=map_structure(d,bars,minutes)
        for aligned in (True,False):
            family=f"{tf}_{'aligned' if aligned else 'zone_reversal'}"
            seq,counts=scan_sequences(bars,zones,biases,minutes,aligned=aligned)
            sig,plans,details,mapped=map_entries(d,seq,book)
            sig,news=filter_news(d,sig,timeline)
            diagnostics[family]=dict(scan=counts,mapped=mapped,news=news)
            for name,policy in (("zone_stop",plans),("retest_stop",retest_plans(d,bars,plans,details))):
                key=f"{family}_{name}_1.5R"
                audit=audit_entries(d,sig,policy,specs)
                diagnostics[family][name]=audit
                print(key,audit["counts"],flush=True)
                for balance,virtual in ((500,True),(500,False),(1000,False)):
                    model=key+("" if virtual else f"_broker_{balance}")
                    r=replay(d,sig,atr,specs,balance,virtual,1.5,(policy,book),events)
                    for trade in r["trades"]:
                        trade["stop_policy"]=name
                        trade["setup"]={k:v for k,v in details[trade["entry_time"]].items() if k!="decision_time"}
                    models[model]=r
                    rows=[(x["entry_time"],x["time"],x["net_R"]) for x in r["trades"]]
                    if virtual: virtual_candidates[model]=rows
                    elif balance==500: candidates[model]=rows
    val=str(pd.Timestamp(a.validation_start,tz="UTC"))
    test=str(pd.Timestamp(a.test_start,tz="UTC"))
    report=dict(status="research_only",models=models,diagnostics=diagnostics,
                selection=select_model(candidates,val,test),
                virtual_selection=select_model(virtual_candidates,val,test),
                execution_ready=False,target_balance=5000,
                news_guard="point_in_time" if timeline is not None else "not_enabled",
                exit_policy="Opposing supply/demand zone, confirmed opposing BOS, or structural stop; no fixed timeout.",
                limitations="Same previously inspected history; independent audit rows are not portfolio executions. V8 spread guard unchanged. Retest-stop is an experimental alternative; no performance claim. Approximate OHLC spread/slippage and fixed FX, no margin or swap.")
    Path(a.out).write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(dict(selection=report["selection"],models={k:{x:y for x,y in v.items() if x!="trades"} for k,v in models.items()}),indent=2),flush=True)


if __name__=="__main__":
    main()
