"""Read-only demo MT5 data refresh and research retraining."""
import argparse
import json
import time
from pathlib import Path
import tempfile
import pandas as pd
import MetaTrader5 as mt5
from backtesting.two_market_replay import _bars
from backtesting.learning_cycle import cycle

def refresh(directory):
    directory=Path(directory)
    if not mt5.initialize():
        raise RuntimeError(str(mt5.last_error()))
    try:
        account=mt5.account_info()
        if account is None or account.trade_mode!=mt5.ACCOUNT_TRADE_MODE_DEMO:
            raise RuntimeError("Demo account required")
        symbol=next((s for s in ("XAUUSDm","XAUUSD") if mt5.symbol_info(s) is not None),None)
        if symbol is None or not mt5.symbol_select(symbol,True):
            raise RuntimeError("Gold unavailable")
        if abs(mt5.symbol_info(symbol).point-.001)>1e-10:
            raise RuntimeError("Unexpected gold point size")
        now=pd.Timestamp.now(tz="UTC")
        pending=[]
        for name,tf,minutes in (("M1",mt5.TIMEFRAME_M1,1),("M5",mt5.TIMEFRAME_M5,5),("M15",mt5.TIMEFRAME_M15,15),("H1",mt5.TIMEFRAME_H1,60)):
            path=directory/f"XAUUSD_{name}.csv"
            old=_bars(pd.read_csv(path))
            start=old.timestamp.max()-pd.Timedelta(days=2)
            rates=mt5.copy_rates_range(symbol,tf,start.to_pydatetime(),now.to_pydatetime())
            if rates is None or len(rates)==0:
                raise RuntimeError(f"{name}: {mt5.last_error()}")
            new=pd.DataFrame(rates)
            new["timestamp"]=pd.to_datetime(new.pop("time"),unit="s",utc=True)
            new=new[new.timestamp+pd.Timedelta(minutes=minutes)<=now]
            new=_bars(new)
            new=new[new.timestamp>old.timestamp.max()]
            merged=_bars(pd.concat([old,new],ignore_index=True))
            pending.append((path,merged,len(new)))
        for path,merged,count in pending:
            if count:
                with tempfile.NamedTemporaryFile(dir=directory,suffix=".tmp",delete=False) as handle:
                    tmp=Path(handle.name)
                try:
                    merged.to_csv(tmp,index=False)
                    for attempt in range(6):
                        try:
                            tmp.replace(path)
                            break
                        except PermissionError:
                            if attempt == 5:
                                raise
                            time.sleep(0.5 * (attempt + 1))
                finally:
                    tmp.unlink(missing_ok=True)
        return {p.stem:n for p,_,n in pending}
    finally:
        mt5.shutdown()

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="market_data/scalping")
    p.add_argument("--out",default="learning_history.json")
    p.add_argument("--interval",type=int,default=3600)
    p.add_argument("--watch",action="store_true")
    p.add_argument("--train-interval",type=int,default=1800)
    p.add_argument("--calendar",action="store_true",help="Collect Forex Factory and study gold releases")
    p.add_argument("--calendar-db",default="market_data/calendar/forex_factory.sqlite")
    p.add_argument("--calendar-out",default="forex_factory_research.json")
    a=p.parse_args()
    if a.train_interval<60: p.error("Training interval must be at least 60 seconds")
    next_train=0.0
    next_calendar=0.0
    if a.interval<60: p.error("Minimum interval is 60 seconds")
    while True:
        try:
            print(json.dumps({"new_candles":refresh(a.directory)},indent=2),flush=True)
            if not a.watch or time.monotonic()>=next_train:
                print(json.dumps(cycle(a.directory,a.out),indent=2),flush=True)
                next_train=time.monotonic()+a.train_interval
        except Exception as exc:
            if not a.watch: raise
            print(f"Refresh or learning failed: {exc}",flush=True)
        if a.calendar and (not a.watch or time.monotonic()>=next_calendar):
            next_calendar=time.monotonic()+1800
            try:
                from market_data.forex_factory_calendar import cycle as calendar_cycle
                print(json.dumps({"forex_factory":calendar_cycle(a.directory,a.calendar_db,a.calendar_out)},indent=2),flush=True)
            except Exception as exc:
                if not a.watch: raise
                print(f"Calendar research failed: {exc}",flush=True)
        if not a.watch: break
        time.sleep(a.interval)

if __name__=="__main__":
    main()
