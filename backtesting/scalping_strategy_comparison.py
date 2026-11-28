"""Offline experimental gold replay; never submits orders."""
import argparse
import json
import math
from pathlib import Path
from collections import Counter
from zoneinfo import ZoneInfo
import pandas as pd
from backtesting.two_market_replay import _bars

def run(directory, start, end, factor=1744.0, commission=0.0, slippage=0.01, strategy="sweep"):
    if not all(math.isfinite(x) for x in (factor, commission, slippage)) or factor<=0 or min(commission,slippage)<0:
        raise ValueError("Invalid cost assumptions")
    frames={t:_bars(pd.read_csv(Path(directory)/f"XAUUSD_{t}.csv")) for t in ("M1","M5","M15","H1")}
    f=frames["M1"]
    spread=pd.to_numeric(f.spread,errors="raise")
    if not spread.map(math.isfinite).all() or (spread<=0).any():
        raise ValueError("Invalid spread points")
    start,end=pd.Timestamp(start,tz="UTC"),pd.Timestamp(end,tz="UTC")
    if start>=end: raise ValueError("Invalid period")
    # Higher timeframe values become available only at candle close.
    for tf,minutes in (("M5",5),("M15",15),("H1",60)):
        h=frames[tf]
        h=pd.DataFrame({"available":h.timestamp+pd.Timedelta(minutes=minutes),tf:h.close-h.close.shift(9)})
        f=pd.merge_asof(f,h,left_on="timestamp",right_on="available",direction="backward",tolerance=pd.Timedelta(minutes=minutes)).drop(columns="available")
    # At each bar open, previous three M1 candles are already closed.
    lo=f.low.shift(4).rolling(20).min()
    hi=f.high.shift(4).rolling(20).max()
    atr=(f.high-f.low).shift(4).rolling(20).mean()
    buy=(f.low.shift(3)<lo)&(f.close.shift(3)>lo)&(f.close.shift(2)>f.high.shift(3))&(f.close.shift(1)>f.close.shift(2))
    sell=(f.high.shift(3)>hi)&(f.close.shift(3)<hi)&(f.close.shift(2)<f.low.shift(3))&(f.close.shift(1)<f.close.shift(2))
    if strategy=="rejection":
        buy=(f.low.shift(1)<=lo)&(f.close.shift(1)>lo)&(f.close.shift(1)>f.open.shift(1))
        sell=(f.high.shift(1)>=hi)&(f.close.shift(1)<hi)&(f.close.shift(1)<f.open.shift(1))
    elif strategy=="continuation":
        buy=(f.close.shift(2)<f.open.shift(2))&(f.close.shift(1)>f.high.shift(2))
        sell=(f.close.shift(2)>f.open.shift(2))&(f.close.shift(1)<f.low.shift(2))
    elif strategy=="breakout":
        buy=(f.close.shift(2)>hi)&(f.low.shift(1)<=hi)&(f.close.shift(1)>hi)
        sell=(f.close.shift(2)<lo)&(f.high.shift(1)>=lo)&(f.close.shift(1)<lo)
    elif strategy=="fvg":
        buy=(f.low.shift(2)>f.high.shift(4))&(f.low.shift(1)<=f.low.shift(2))&(f.close.shift(1)>f.low.shift(2))
        sell=(f.high.shift(2)<f.low.shift(4))&(f.high.shift(1)>=f.high.shift(2))&(f.close.shift(1)<f.high.shift(2))
    elif strategy!="sweep":
        raise ValueError("Unknown strategy")
    f["buy"]=buy&(f.M5>0)&(f.M15>0)&(f.H1>0)
    f["sell"]=sell&(f.M5<0)&(f.M15<0)&(f.H1<0)
    f["buy_stop"]=f.low.shift(1).rolling(3).min()-.1*atr
    f["sell_stop"]=f.high.shift(1).rolling(3).max()+.1*atr
    f["atr"]=atr
    f["continuous"]=f.timestamp.diff().eq(pd.Timedelta(minutes=1)).rolling(3).sum().eq(3)
    balance=peak=500.0
    dd=0.0
    positions=[]
    max_open=0
    max_reserved_pct=0.0
    trades=[]
    rejects=Counter()
    signals=0
    required_balances=[]
    day=None
    entries=0
    day_balance=balance
    last=None
    for r in f[(f.timestamp>=start)&(f.timestamp<end)].itertuples():
        last=r
        ny=r.timestamp.tz_convert("America/New_York")
        london=r.timestamp.tz_convert("Europe/London")
        if ny.date()!=day:
            day=ny.date(); entries=0; day_balance=balance
        offset=r.spread*.001
        if r.continuous and (r.buy or r.sell) and ny.weekday()<5 and (8<=ny.hour<16 or 8<=london.hour<16):
            signals+=1
            side=1 if r.buy else -1
            entry=r.open+(offset if side==1 else 0)+side*slippage
            stop=r.buy_stop if side==1 else r.sell_stop
            distance=side*(entry-stop)
            loss=(distance+slippage)*factor+2*commission
            if distance>0 and loss>0:
                required_balances.append(loss*.01/.01)
            if distance<=0 or loss<=0:
                rejects["invalid_stop"]+=1
            elif len(positions)>=10:
                rejects["position_limit"]+=1
            elif entries>=10 or balance<=day_balance*.95:
                rejects["daily_guard"]+=1
            else:
                # Reserve full original stop risk, including modeled costs.
                reserved=sum(p["risk"] for p in positions)
                equity_open=balance+sum((r.open+(offset if p["side"]==-1 else 0)-p["side"]*slippage-p["entry"])*p["side"]*p["lots"]*factor-2*commission*p["lots"] for p in positions)
                base=max(0,min(balance,equity_open))
                budget=max(0,min(base*.01,base*.03-reserved,base-day_balance*.95-reserved))
                lots=min(.02,math.floor(budget/loss/.01)*.01)
                margin=sum(p["entry"]*p["lots"]*factor/2000 for p in positions)
                if lots<.01:
                    rejects["risk_or_portfolio_budget"]+=1
                elif margin+entry*lots*factor/2000>equity_open:
                    rejects["estimated_margin"]+=1
                else:
                    # Volatility-based net target: at least half planned risk,
                    # at most planned risk, before converting to executable price.
                    risk=lots*loss
                    goal=min(risk,max(.5*risk,.5*r.atr*lots*factor))
                    target=entry+side*((goal+2*commission*lots)/(lots*factor)+slippage)
                    positions.append(dict(side=side,entry=entry,stop=stop,target=target,lots=lots,time=str(r.timestamp),risk=risk,net_target=goal))
                    entries+=1
                    max_open=max(max_open,len(positions))
                    max_reserved_pct=max(max_reserved_pct,100*sum(p["risk"] for p in positions)/base)
        for pos in positions[:]:
            side=pos["side"]
            shift=offset if side==-1 else 0
            o,low,high=r.open+shift,r.low+shift,r.high+shift
            stop,target=pos["stop"],pos["target"]
            hit=low<=stop if side==1 else high>=stop
            win=high>=target if side==1 else low<=target
            if hit or win:
                exit_price=(min(o,stop) if side==1 else max(o,stop)) if hit else target
                exit_price-=side*slippage
                pnl=(exit_price-pos["entry"])*side*pos["lots"]*factor-2*commission*pos["lots"]
                balance+=pnl
                trades.append(dict(**pos,exit=exit_price,exit_time=str(r.timestamp),pnl=pnl,balance=balance,reason="STOP" if hit else "TARGET"))
                positions.remove(pos)
        equity=balance
        for pos in positions:
            mark=r.close+(offset if pos["side"]==-1 else 0)-pos["side"]*slippage
            equity+=(mark-pos["entry"])*pos["side"]*pos["lots"]*factor-2*commission*pos["lots"]
        peak=max(peak,equity)
        dd=max(dd,(peak-equity)/peak)
    if last is None: raise ValueError("No bars in requested period")
    return dict(strategy=strategy,minimum_required_balance=min(required_balances,default=None),median_required_balance=float(pd.Series(required_balances,dtype=float).median()) if required_balances else None,start=start.isoformat(),end_exclusive=end.isoformat(),starting_balance=500,ending_balance=balance,ending_equity=equity,net_realized=balance-500,signals=signals,closed=len(trades),win_rate=sum(t["pnl"]>0 for t in trades)/len(trades) if trades else None,max_close_mark_drawdown_pct=dd*100,rejections=dict(rejects),open_positions=positions,max_simultaneous_positions=max_open,max_entry_reserved_risk_pct=max_reserved_pct,trades=trades,assumptions=dict(zar_per_price_unit_per_lot=factor,commission_per_lot_per_side=commission,slippage_price=slippage,leverage=2000,ohlc="bid",spread="historical bar points; constant within each bar",news="not modeled",margin="approximate"),note="Continuous multi-position research only; gaps can exceed planned risk; no orders.")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="market_data/scalping")
    p.add_argument("--start",default="2026-08-19")
    p.add_argument("--end",default="2026-10-01")
    p.add_argument("--out",default="continuous_scalping_replay.json")
    p.add_argument("--factor",type=float,default=1744)
    p.add_argument("--commission",type=float,default=0)
    p.add_argument("--slippage",type=float,default=.01)
    p.add_argument("--strategy",choices=["sweep","rejection","continuation","breakout","fvg"],default="sweep")
    a=p.parse_args()
    result=run(a.directory,a.start,a.end,a.factor,a.commission,a.slippage,a.strategy)
    Path(a.out).write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k!="trades"},indent=2))
if __name__=="__main__":
    main()
