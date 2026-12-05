"""V9: sequential zone sweep -> displacement/BOS -> retest. Research only.

Signals are computed at candle close; entry is the next available contiguous
M1 open. V8's structure-managed replay handles fills and risk.
"""
import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from backtesting.gold_v8 import replay, structure_events
from backtesting.gold_model_selection import select_model
from strategy.gold_zones import detect_zones

MINUTE = pd.Timedelta(minutes=1)


def load_bars(path, spread=False):
    d = pd.read_csv(path)
    d["timestamp"] = pd.to_datetime(d.timestamp, utc=True)
    d = d.sort_values("timestamp").set_index("timestamp")
    v = d[["open", "high", "low", "close"]]
    if (d.empty or d.index.hasnans or d.index.has_duplicates
            or not np.isfinite(v.to_numpy(dtype=float)).all()
            or (v <= 0).any().any()
            or (v.high < v[["open", "close", "low"]].max(axis=1)).any()
            or (v.low > v[["open", "close"]].min(axis=1)).any()):
        raise ValueError(f"Invalid OHLC: {path}")
    if spread and (not np.isfinite(d.spread.to_numpy(dtype=float)).all() or (d.spread < 0).any()):
        raise ValueError(f"Invalid spread: {path}")
    return d


def zone_context(times, frames):
    """Native completed H1/M15 bars only, with stable zone identity."""
    prepared = [(tf, data, data.index + minutes * MINUTE)
                for tf, minutes, data in frames]
    cache = {}
    book, biases = [], []
    for t in times:
        indices = tuple(int(closes.searchsorted(t, side="right"))
                        for _, _, closes in prepared)
        if indices not in cache:
            zones, bias = [], 0
            for (tf, data, closes), k in zip(prepared, indices):
                f = data.iloc[max(0, k-100):k]
                if len(f) < 50:
                    continue
                if tf == "H1":
                    ema = f.close.ewm(span=50, adjust=False).mean().iloc[-1]
                    bias = int(np.sign(f.close.iloc[-1] - ema))
                for z in detect_zones(f):
                    if z["state"] == "active":
                        zones.append(dict(z, timeframe=tf,
                            id=(tf, str(f.index[z["origin"]]), str(f.index[z["confirmed"]]))))
            # Freshness evaluated below on every bar, not cached at first lookup.
            cache[indices] = zones, bias
        zones, bias = cache[indices]
        fresh = {tf for (tf, _, closes), k in zip(prepared, indices)
                 if k and t-closes[k-1] <= (60 if tf=="H1" else 15)*MINUTE}
        book.append([z for z in zones if z["timeframe"] in fresh])
        biases.append(bias if "H1" in fresh else 0)
    return book, np.asarray(biases, dtype=int)


def scan_sequences(bars, zones, biases, minutes=1, *, lookback=20,
                   bos_expiry=12, retest_expiry=12, aligned=True):
    """One active setup per direction, consume first retest, no future bars.

    Sweep uses a prior rolling liquidity extreme; BOS uses a previously
    confirmed 2+2 swing, plus median-range displacement. Retest may be at
    broken structure or a displacement FVG formed by the BOS candle.
    """
    if not (len(bars)==len(zones)==len(biases)) or lookback<5:
        raise ValueError("Invalid scan inputs")
    o,h,l,c = (bars[k].to_numpy(dtype=float) for k in ("open","high","low","close"))
    duration = minutes*MINUTE
    signals = []
    counts = Counter()
    state = {}
    pivots = {1: None, -1: None}
    contiguous = 0
    for i,t in enumerate(bars.index):
        if i == 0 or t-bars.index[i-1] != duration:
            counts["gap_reset"] += len(state)
            state.clear()
            pivots = {1: None, -1: None}
            contiguous = 1
        else:
            contiguous += 1
        # At candle i OPEN, only pivots through candle i-1 are known.
        if contiguous >= 6:
            j=i-3
            if h[j] > max(h[j-2:j].max(), h[j+1:j+3].max()):
                pivots[1]=(j,float(h[j]))
            if l[j] < min(l[j-2:j].min(), l[j+1:j+3].min()):
                pivots[-1]=(j,float(l[j]))
        if contiguous <= lookback:
            continue
        typical=float(np.median(h[i-lookback:i]-l[i-lookback:i]))
        if typical<=0:
            continue
        active={z["id"]:z for z in zones[i]}
        consumed=set()
        for side,p in list(state.items()):
            if (p["zone_id"] not in active or (aligned and biases[i]!=side)
                    or side*( (l[i] if side==1 else h[i]) - p["invalidation"])<=0):
                counts["invalidated"]+=1; del state[side]; consumed.add(side); continue
            if p["bos"] is None:
                if i-p["sweep"]>bos_expiry:
                    counts["bos_expired"]+=1; del state[side]; consumed.add(side); continue
                if side*(c[i]-p["level"])>0:
                    if side*(c[i]-o[i])<.6*typical:
                        counts["weak_break"]+=1; del state[side]; consumed.add(side); continue
                    p["bos"]=i
                    if side==1 and l[i]>h[i-2]:
                        p["fvg"]=(float(h[i-2]),float(l[i]))
                    elif side==-1 and h[i]<l[i-2]:
                        p["fvg"]=(float(h[i]),float(l[i-2]))
                    counts["bos"]+=1
                continue
            if i-p["bos"]>retest_expiry:
                counts["retest_expired"]+=1; del state[side]; consumed.add(side); continue
            tolerance=.10*typical
            level=p["level"]
            # A deep close through the broken structure cancels the setup.
            if side*(c[i]-level)<-tolerance:
                counts["failed_retest"]+=1; del state[side]; consumed.add(side); continue
            level_touch=l[i]<=level+tolerance and h[i]>=level-tolerance
            fvg=p.get("fvg")
            fvg_touch=bool(fvg and l[i]<=fvg[1] and h[i]>=fvg[0])
            if not (level_touch or fvg_touch):
                continue
            # First touch must reject in expected direction, with closed confirmation.
            fvg_ok=fvg_touch and (c[i]>fvg[1] if side==1 else c[i]<fvg[0])
            level_ok=level_touch and side*(c[i]-level)>0
            if side*(c[i]-o[i])>0 and side*(c[i]-level)>0 and (level_ok or fvg_ok):
                signals.append(dict(p, side=side, retest=i, retest_time=str(t),
                    decision_time=t+duration, close=float(c[i]),
                    retest_type="BOS" if level_ok else "FVG"))
                counts["confirmed_retests"]+=1
            else:
                counts["unconfirmed_first_touch"]+=1
            del state[side]; consumed.add(side)
        low=float(l[i-lookback:i].min()); high=float(h[i-lookback:i].max())
        sweeps=[side for side in (1,-1) if (l[i]<low<c[i] if side==1 else h[i]>high>c[i])]
        if len(sweeps)!=1:
            if len(sweeps)==2: counts["ambiguous_sweep"]+=1
            continue
        side=sweeps[0]; counts["liquidity_sweeps"]+=1
        if side in state or side in consumed:
            continue
        if aligned and biases[i]!=side:
            counts["bias_rejected"]+=1; continue
        own=[z for z in zones[i] if z["side"]==("bullish" if side==1 else "bearish")
             and l[i]<=z["high"] and h[i]>=z["low"]
             and (c[i]>z["low"] if side==1 else c[i]<z["high"])]
        if not own:
            counts["no_sweep_zone"]+=1; continue
        pivot=pivots[side]
        if (pivot is None or i-pivot[0]>lookback
                or side*(pivot[1]-c[i])<=0):
            counts["no_structure_level"]+=1; continue
        z=min(own,key=lambda z: (abs(c[i]-(z["low"]+z["high"])/2),z["id"]))
        invalidation=min(l[i],z["low"]) if side==1 else max(h[i],z["high"])
        state[side]=dict(zone_id=z["id"],zone_timeframe=z["timeframe"],
                         sweep=i,sweep_time=str(t),level=pivot[1],bos=None,
                         invalidation=float(invalidation),fvg=None)
        counts["zone_sweeps"]+=1
    return signals, dict(counts)


def map_entries(m1, sequences, zone_book):
    """Recheck active entry zone and choose nearest opposing zone at entry."""
    sig=np.zeros(len(m1),dtype=int)
    plans=[None]*len(m1)
    details={}
    counts=Counter()
    for p in sequences:
        i=int(m1.index.searchsorted(p["decision_time"]))
        if (i<1 or i>=len(m1) or m1.index[i]!=p["decision_time"]
                or m1.index[i]-m1.index[i-1]!=MINUTE):
            counts["missing_next_m1"]+=1; continue
        if not any(z["id"]==p["zone_id"] for z in zone_book[i]):
            counts["zone_invalid_at_entry"]+=1; continue
        side=p["side"]; price=p["close"]
        targets=[z["low"] if side==1 else z["high"] for z in zone_book[i]
                 if z["side"]==("bearish" if side==1 else "bullish")
                 and (z["low"]>price if side==1 else z["high"]<price)]
        if not targets:
            counts["no_opposing_target"]+=1; continue
        target=min(targets) if side==1 else max(targets)
        if plans[i] is not None:
            # Two simultaneous directional setups are not a single executable signal.
            sig[i-1]=0; plans[i]=None; details.pop(str(m1.index[i]),None)
            counts["conflicting_entry"]+=1; continue
        sig[i-1]=side
        plans[i]=(side,p["invalidation"]-side*.01,target)
        details[str(m1.index[i])]=p
        counts["mapped_entries"]+=1
    return sig,plans,details,dict(counts)


def map_structure(m1, bars, minutes):
    if minutes==1:
        return structure_events(m1)
    src,levels=structure_events(bars, minutes)
    events=np.zeros(len(m1),dtype=int); protected=np.full(len(m1),np.nan)
    for j in np.flatnonzero(src):
        # M5 close is the NEXT M1 open; replay acts on prior M1 close.
        last=bars.index[j]+(minutes-1)*MINUTE
        i=int(m1.index.searchsorted(last))
        if i<len(m1) and m1.index[i]==last:
            events[i]=src[j]; protected[i]=levels[j]
    return events,protected


def filter_news(m1, sig, timeline):
    """Remove entries without point-in-time coverage; exits stay structural."""
    if timeline is None:
        return sig, {"news_guard_disabled": True}
    sig=sig.copy()
    counts=Counter()
    for j in np.flatnonzero(sig):
        if j+1>=len(m1):
            sig[j]=0
            continue
        status=timeline.status(m1.index[j+1].to_pydatetime())
        counts[status["reason"]]+=1
        if not status["allowed"]:
            sig[j]=0
    return sig,dict(counts)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--data",default="market_data/gold_validation/XAUUSD_M1.csv")
    p.add_argument("--specs",default="broker_specs.json")
    p.add_argument("--out",default="gold_v9_report.json")
    p.add_argument("--validation-start",default="2026-10-01")
    p.add_argument("--test-start",default="2026-11-01")
    p.add_argument("--calendar-db",help="Point-in-time Forex Factory archive; missing coverage blocks entries")
    a=p.parse_args()
    folder=Path(a.data).parent
    d=load_bars(a.data,spread=True)
    m5=load_bars(folder/"XAUUSD_M5.csv")
    htf=[(tf,minutes,load_bars(folder/f"XAUUSD_{tf}.csv"))
         for tf,minutes in (("H1",60),("M15",15))]
    specs=json.loads(Path(a.specs).read_text(encoding="utf-8-sig"))["XAUUSD"]
    book,biases=zone_context(d.index,htf)
    timeline=None
    if a.calendar_db:
        from market_data.forex_factory_calendar import Archive
        timeline=Archive(a.calendar_db).timeline((d.index[-1]+MINUTE).to_pydatetime())
    # Current M5 bars outside the M1 simulation range are unnecessary.
    m5=m5.loc[(m5.index>=d.index[0]-pd.Timedelta(hours=3)) & (m5.index<=d.index[-1])]
    m5book,m5bias=zone_context(m5.index,htf)
    atr=pd.concat([d.high-d.low,(d.high-d.close.shift()).abs(),
                   (d.low-d.close.shift()).abs()],axis=1).max(axis=1).rolling(14).mean().to_numpy()
    models={}; diagnostic={}; broker_selection={}; virtual_selection={}
    for tf,bars,zones,bias,minutes in (("M1",d,book,biases,1),("M5",m5,m5book,m5bias,5)):
        events=map_structure(d,bars,minutes)
        for aligned in (True,False):
            family=f"{tf}_{'aligned' if aligned else 'zone_reversal'}"
            seq,counts=scan_sequences(bars,zones,bias,minutes,aligned=aligned)
            sig,plans,details,mapped=map_entries(d,seq,book)
            sig,news=filter_news(d,sig,timeline)
            diagnostic[family]=dict(counts,**mapped,news=news)
            print(family,diagnostic[family],flush=True)
            for rr in (1.5,2.0):
                for balance,virtual in ((500,True),(500,False),(1000,False)):
                    key=f"{family}_{rr}R"+("" if virtual else f"_broker_{balance}")
                    r=replay(d,sig,atr,specs,balance,virtual,rr,(plans,book),events)
                    for trade in r["trades"]:
                        meta=details[trade["entry_time"]]
                        trade["setup"]={k:v for k,v in meta.items() if k!="decision_time"}
                        trade["entry_timeframe"]=tf
                        trade["bos_time"]=str(bars.index[meta["bos"]])
                    models[key]=r
                    rows=[(x["entry_time"],x["time"],x["net_R"]) for x in r["trades"]]
                    if virtual: virtual_selection[key]=rows
                    elif balance==500: broker_selection[key]=rows
    validation=str(pd.Timestamp(a.validation_start,tz="UTC"))
    test=str(pd.Timestamp(a.test_start,tz="UTC"))
    report=dict(models=models,selection=select_model(broker_selection,validation,test),
                virtual_selection=select_model(virtual_selection,validation,test),
                diagnostics=diagnostic,target_balance=5000,execution_ready=False,
                news_guard="point_in_time" if timeline is not None else "not_enabled",
                entry_policy="Confirmed HTF zone sweep, displacement BOS, first BOS/FVG retest; next M1 open.",
                exit_policy="V8 structure management, with M1 or M5 BOS matching setup timeframe; no time limit.",
                limitations="Previously inspected data; fixed FX, OHLC spread/slippage approximation, no margin, swap or tick chronology. News guard optional; no historical coverage inferred. Zone-reversal variant does not require H1 trend alignment. Virtual sizing not executable. End-of-history liquidation artificial.")
    Path(a.out).write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({**report,"models":{k:{a:b for a,b in v.items() if a!="trades"} for k,v in models.items()}},indent=2))


if __name__=="__main__":
    main()
