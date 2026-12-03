"""Offline research replay; no MT5 orders."""
import argparse
import json
from pathlib import Path
import pandas as pd
from strategy.sequential_smc import detect_setup

def load(root, tf):
    d = pd.read_csv(root / f"XAUUSD_{tf}.csv")
    d["timestamp"] = pd.to_datetime(d.timestamp, utc=True)
    d = d.sort_values("timestamp").reset_index(drop=True)
    if d.timestamp.duplicated().any():
        raise ValueError("Duplicate timestamps")
    return d

def run(root, balance, specs, virtual=False):
    d = load(root, "M1")
    h = load(root, "H1")
    h["bias"] = h.close.diff(9)
    h["available"] = h.timestamp + pd.Timedelta(hours=1)
    d = pd.merge_asof(d, h[["available","bias"]], left_on="timestamp", right_on="available", tolerance=pd.Timedelta(hours=1))
    factor = float(specs["zar_per_price_unit_per_lot"])
    slip = max(.01,float(specs["slippage"]))
    fee = float(specs["commission_zar_per_lot_per_side"])
    if abs(float(specs["min_lot"])-.01)>1e-9 or abs(float(specs["lot_step"])-.01)>1e-9:
        raise ValueError("Replay requires .01 minimum and step")
    start = balance
    trades = []
    rejects = {}
    signals = 0
    required_balances = []
    pos = None
    day = None
    entries = 0
    day_start = balance
    peak = balance
    dd = 0.
    def reject(reason):
        rejects[reason] = rejects.get(reason,0)+1
    for i in range(40,len(d)):
        r = d.iloc[i]
        t = r.timestamp
        ny = t.tz_convert("America/New_York")
        if day != ny.date():
            day = ny.date()
            entries = 0
            day_start = balance
        spread = float(r.spread)*.001
        if pos:
            side,entry,stop,target,lot,opened = pos
            offset = spread if side == -1 else 0.
            o,hi,lo = r.open+offset,r.high+offset,r.low+offset
            hit_stop = lo<=stop if side==1 else hi>=stop
            hit_target = hi>=target if side==1 else lo<=target
            if hit_stop or hit_target or i-opened>=60:
                exit_price = (min(o,stop) if side==1 else max(o,stop)) if hit_stop else target if hit_target else r.close+offset
                pnl = (side*(exit_price-entry)-slip)*factor*lot-2*fee*lot
                balance += pnl
                trades.append({"time":str(t),"side":side,"lot":lot,"pnl":pnl,"balance":balance})
                peak=max(peak,balance)
                dd=max(dd,(peak-balance)/peak*100)
                pos=None
            continue
        if entries>=10 or balance<=day_start*.95 or balance<=0:
            continue
        london=t.tz_convert("Europe/London")
        if not (8<=london.hour<16 or 8<=ny.hour<16):
            continue
        window=d.iloc[i-40:i]
        if t-window.timestamp.iloc[-1]!=pd.Timedelta(minutes=1) or window.timestamp.iloc[-1]-window.timestamp.iloc[0]!=pd.Timedelta(minutes=39):
            continue
        bias=window.bias.iloc[-1]
        if pd.isna(bias) or bias==0:
            continue
        setup=detect_setup(window,"bullish" if bias>0 else "bearish")
        if setup is None:
            continue
        signals+=1
        side=1 if setup.side=="buy" else -1
        prev_spread=float(window.spread.iloc[-1])*.001
        entry=float(r.open)+(prev_spread if side==1 else 0)+side*slip
        stop=setup.stop-(.001 if side==1 else -prev_spread-.001)
        dist=side*(entry-stop)
        if dist<=prev_spread+.02:
            reject("invalid_or_tight_stop")
            continue
        lot=next((v for v in (.02,.01) if v<=float(specs["max_lot"]) and (dist+slip)*factor*v+2*fee*v<=balance*.01),None)
        unit_risk = (dist+slip)*factor+2*fee
        required_balances.append(unit_risk*.01/.01)
        if virtual:
            lot = balance*.01/unit_risk
        if lot is None:
            reject("exceeds_one_percent_risk")
            continue
        pos=(side,entry,stop,entry+side*2*dist,lot,i)
        entries+=1
        # Evaluate entry candle immediately, conservatively stop first.
        offset=spread if side==-1 else 0.
        hit_stop=r.low+offset<=stop if side==1 else r.high+offset>=stop
        target=pos[3]
        hit_target=r.high+offset>=target if side==1 else r.low+offset<=target
        if hit_stop or hit_target:
            exit_price=stop if hit_stop else target
            pnl=(side*(exit_price-entry)-slip)*factor*lot-2*fee*lot
            balance+=pnl
            trades.append({"time":str(t),"side":side,"lot":lot,"pnl":pnl,"balance":balance})
            peak=max(peak,balance)
            dd=max(dd,(peak-balance)/peak*100)
            pos=None
    return {"mode":"virtual_fractional" if virtual else "broker_limited","minimum_required_balance":min(required_balances,default=None),"required_balances":required_balances,"net_realized":balance-start,"status":"research_only","starting_balance":start,"ending_realized_balance":balance,"signals":signals,"closed":len(trades),"win_rate":sum(x["pnl"]>0 for x in trades)/len(trades) if trades else None,"closed_drawdown_pct":dd,"rejected":rejects,"open_at_end":pos is not None,"trades":trades}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--data",default="market_data/scalping")
    p.add_argument("--specs",required=True)
    p.add_argument("--out",default="sequential_smc_report.json")
    a=p.parse_args()
    specs=json.loads(Path(a.specs).read_text(encoding="utf-8-sig"))["XAUUSD"]
    results=[run(Path(a.data),b,specs,virtual=v) for v in (False,True) for b in (500.,1000.)]
    report={"limitations":"H1 nine-bar change proxy; M1 OHLC, approximate historical spread and fixed FX, assumed .01 slippage, no margin/news/floating drawdown, virtual lots are not broker executable; no independent holdout, gap risk; not execution-ready.","results":results}
    Path(a.out).write_text(json.dumps(report,indent=2))
    print(json.dumps([{k:v for k,v in r.items() if k not in ("trades","required_balances")} for r in results],indent=2))

if __name__=="__main__":
    main()
