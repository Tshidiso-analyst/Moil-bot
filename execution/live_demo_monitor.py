"""Demo-only live monitoring and closed-candle strategy diagnostics.

No orders are sent: a verified news feed and validated strategy are prerequisites.
Run: python -m execution.live_demo_monitor
"""
import argparse
import json
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import pandas as pd
from strategy.trade_decision import TradeDecisionEngine
from execution.orchestrator import TradeExecutionOrchestrator

def snapshot(mt5):
    account = mt5.account_info()
    if account is None or account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
        raise RuntimeError("Verified demo account required")
    if account.currency != "ZAR":
        raise RuntimeError("ZAR demo account required for ZAR target")
    positions = mt5.positions_get()
    deals = mt5.history_deals_get(datetime.now(timezone.utc)-timedelta(days=30), datetime.now(timezone.utc))
    if positions is None or deals is None:
        raise RuntimeError("Broker positions or history unavailable")
    return dict(time=datetime.now(timezone.utc).isoformat(), balance=account.balance,
        equity=account.equity, margin=account.margin, free_margin=account.margin_free,
        floating_profit=account.profit, risk_budget=min(account.balance,account.equity)*0.01,
        target=20000, progress_percent=account.balance/20000*100,
        positions=[dict(ticket=p.ticket,symbol=p.symbol,volume=p.volume,entry=p.price_open,
            stop=p.sl,target=p.tp,profit=p.profit,swap=p.swap) for p in positions],
        recent_exit_deals=[dict(ticket=d.ticket,position_id=d.position_id,symbol=d.symbol,
            time=datetime.fromtimestamp(d.time,timezone.utc).isoformat(),price=d.price,
            profit=d.profit,commission=d.commission,swap=d.swap,fee=d.fee,
            exit_deal_net=d.profit+d.commission+d.swap+d.fee)
            for d in deals if d.entry in (mt5.DEAL_ENTRY_OUT,mt5.DEAL_ENTRY_OUT_BY)][-100:])

def assess(mt5):
    rates=mt5.copy_rates_from_pos("XAUUSDm",mt5.TIMEFRAME_M15,1,250)
    if rates is None or len(rates)<30:
        raise RuntimeError("Insufficient completed candles")
    frame=pd.DataFrame(rates)
    frame["timestamp"]=pd.to_datetime(frame["time"],unit="s",utc=True)
    assessment=TradeDecisionEngine().assess("XAUUSD",frame,proposed_risk_percent=1.0,high_impact_news=True)
    plan=TradeExecutionOrchestrator(mt5,allow_execution=False).build_execution_plan(
        symbol="XAUUSDm",dataframe=frame,fundamental_bias="neutral",assessment=assessment,
        proposed_risk_percent=1.0,daily_loss_percent=0,current_exposure_percent=0,
        account_balance=0,risk_percent=1.0)
    return dict(candle=str(frame.timestamp.iloc[-1]),direction=assessment.direction,
        session=assessment.session,confirmed=assessment.confirmation,reasons=assessment.reasons,
        plan_reason=plan.reason,execution="disabled: news unverified; strategy validation pending")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--interval",type=float,default=5)
    parser.add_argument("--out",default="live_demo_status.json")
    args=parser.parse_args()
    if not 1<=args.interval<=300:
        parser.error("interval must be between 1 and 300 seconds")
    import MetaTrader5 as mt5
    if not mt5.initialize():
        raise RuntimeError(mt5.last_error())
    try:
        if not mt5.symbol_select("XAUUSDm",True):
            raise RuntimeError("Gold symbol unavailable")
        while True:
            data=snapshot(mt5)
            try:
                data["analysis"]=assess(mt5)
            except Exception as exc:
                data["analysis"]={"execution":"disabled","error":str(exc)}
            path=Path(args.out)
            tmp=path.with_suffix(path.suffix+".tmp")
            tmp.write_text(json.dumps(data,indent=2),encoding="utf-8")
            tmp.replace(path)
            print(json.dumps(data),flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        mt5.shutdown()

if __name__=="__main__":
    main()
