"""Gold-only M1 scalping research monitor. Never submits orders."""
import json
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import pandas as pd

def assess(frames, now):
    if now.tzinfo is None:
        raise ValueError("Timezone required")
    for tf, minutes in {"M1":1,"M5":5,"M15":15,"H1":60}.items():
        f=frames[tf]
        f=f.loc[f.timestamp + pd.Timedelta(minutes=minutes)<=now].sort_values("timestamp")
        if len(f)<30 or not f[["open","high","low","close"]].apply(lambda s: s.between(0,float("inf"),inclusive="neither")).all().all():
            return {"direction":"WAIT","reason":"Invalid or insufficient closed candles"}
        frames={**frames,tf:f}
    london=now.astimezone(ZoneInfo("Europe/London")).hour
    ny=now.astimezone(ZoneInfo("America/New_York")).hour
    if not (8<=london<16 or 8<=ny<16):
        return {"direction":"WAIT","reason":"Outside active sessions"}
    if now-pd.Timestamp(frames["M1"].timestamp.iloc[-1])>pd.Timedelta(minutes=3):
        return {"direction":"WAIT","reason":"Stale candles"}
    slopes=[float(frames[t].close.iloc[-1]-frames[t].close.iloc[-10]) for t in ("H1","M15","M5")]
    f=frames["M1"]
    prior=f.iloc[-23:-3]
    sweep,shift,entry=f.iloc[-3],f.iloc[-2],f.iloc[-1]
    low,high=float(prior.low.min()),float(prior.high.max())
    atr=float((prior.high-prior.low).mean())
    if atr<=0:
        return {"direction":"WAIT","reason":"No volatility"}
    side=None
    if all(s>0 for s in slopes) and sweep.low<low<sweep.close and shift.close>sweep.high and entry.close>shift.close:
        side="BUY"
        stop=float(min(sweep.low,shift.low,entry.low)-.1*atr)
    elif all(s<0 for s in slopes) and sweep.high>high>sweep.close and shift.close<sweep.low and entry.close<shift.close:
        side="SELL"
        stop=float(max(sweep.high,shift.high,entry.high)+.1*atr)
    if side is None:
        return {"direction":"WAIT","reason":"No aligned sweep and follow-through"}
    price=float(entry.close)
    risk=abs(price-stop)
    return {"direction":side,"entry":price,"stop":stop,"target":price+(2*risk if side=="BUY" else -2*risk),"reason":"Aligned sweep and local structure break","execution":"disabled: research only"}

def main():
    import argparse
    from pathlib import Path
    from market_data.forex_factory_calendar import Archive, DEFAULT_DB
    p=argparse.ArgumentParser()
    p.add_argument("--calendar-db",default=DEFAULT_DB)
    a=p.parse_args()
    import MetaTrader5 as mt5
    if not mt5.initialize():
        raise RuntimeError(mt5.last_error())
    try:
        last=None
        while True:
            a=mt5.account_info()
            if a is None or a.trade_mode!=mt5.ACCOUNT_TRADE_MODE_DEMO or a.currency!="ZAR":
                raise RuntimeError("ZAR demo account required")
            symbol=next((s for s in ("XAUUSDm","XAUUSD") if mt5.symbol_select(s,True)),None)
            if symbol is None:
                raise RuntimeError("Gold symbol unavailable")
            frames={}
            for tf in ("M1","M5","M15","H1"):
                rates=mt5.copy_rates_from_pos(symbol,getattr(mt5,"TIMEFRAME_"+tf),1,100)
                if rates is None or len(rates)<30:
                    raise RuntimeError("Missing "+tf+" candles")
                f=pd.DataFrame(rates)
                f["timestamp"]=pd.to_datetime(f.time,unit="s",utc=True)
                frames[tf]=f
            bar=str(frames["M1"].timestamp.iloc[-1])
            if bar!=last:
                now=datetime.now(timezone.utc)
                try:
                    news=Archive(a.calendar_db).status(now) if Path(a.calendar_db).is_file() else {"allowed":False,"reason":"calendar_missing"}
                except Exception:
                    news={"allowed":False,"reason":"calendar_unavailable"}
                result=assess(frames,now) if news["allowed"] else {"direction":"WAIT","reason":news["reason"]}
                result["news"]=news
                result.update(symbol=symbol,candle=bar,balance=a.balance,equity=a.equity,risk_budget=max(0,min(a.balance,a.equity)*.01),execution="disabled: research only")
                print(json.dumps(result),flush=True)
                last=bar
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        mt5.shutdown()

if __name__=="__main__":
    main()
