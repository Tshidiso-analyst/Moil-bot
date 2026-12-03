"""Read-only gold narrative snapshot. Never submits orders."""
import json
from pathlib import Path
import pandas as pd
from strategy.gold_context import analyse_gold
from strategy.gold_chart import write_chart

def main():
    import MetaTrader5 as mt5
    if not mt5.initialize():
        raise RuntimeError(str(mt5.last_error()))
    try:
        symbol=next((s for s in ("XAUUSDm","XAUUSD") if mt5.symbol_info(s) is not None),None)
        if symbol is None or not mt5.symbol_select(symbol,True):
            raise RuntimeError("Gold symbol unavailable")
        datasets={}
        for tf,count in {"W1":156,"D1":365,"H4":500,"H1":500,"M15":500,"M5":300,"M1":300}.items():
            rates=mt5.copy_rates_from_pos(symbol,getattr(mt5,"TIMEFRAME_"+tf),1,count)
            if rates is None or len(rates)<10:
                raise RuntimeError(f"Insufficient {tf} history: {mt5.last_error()}")
            df=pd.DataFrame(rates).sort_values("time")
            if df.time.duplicated().any():
                raise ValueError(f"Duplicate {tf} timestamps")
            datasets[tf]=df
        report=analyse_gold(symbol,datasets)
        write_chart(datasets['M15'],report,Path('gold_context.html'))
        report["broker_symbol"]=symbol
        report["last_completed_bar_utc"]={tf:str(pd.to_datetime(df.time.iloc[-1],unit="s",utc=True)) for tf,df in datasets.items()}
        report["higher_timeframe_context"]={tf:report["frames"][tf]["bias"] for tf in ("W1","D1","H4","H1")}
        Path("gold_context_report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(json.dumps({k:v for k,v in report.items() if k!="frames"},indent=2))
    finally:
        mt5.shutdown()

if __name__=="__main__":
    main()
