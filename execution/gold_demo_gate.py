"""Research readiness is not order authorization."""
from execution.account_policy import AccountPolicy
from execution.authorization import require_strategy_authorization
from execution.orchestrator import MT5ExecutionService
import math

def readiness(report):
    reasons=[]
    selection=report.get("selection",{})
    if selection.get("status")!="research_only" or not selection.get("model"):
        reasons.append("No selected model")
    for name in ("train","validation","test"):
        m=selection.get(name,{})
        n=m.get("count",0); e=m.get("expectancy")
        if not isinstance(n,int) or n<50 or not isinstance(e,(int,float)) or not math.isfinite(e) or e<=0:
            reasons.append(f"Insufficient positive {name} evidence")
    reasons.append("Independent broker-cost, news and forward-demo validation not established")
    return {"research_metrics_pass":len(reasons)==1,"execution_ready":False,"reasons":reasons}

def route_demo(mt5, report, assessment, order, *, enabled=False):
    """Fail closed until independent validation and strategy authorization exist."""
    AccountPolicy(mode="demo",execution_enabled=enabled).verify(mt5,mt5.account_info())
    gate=readiness(report)
    if not gate["execution_ready"]:
        raise RuntimeError("; ".join(gate["reasons"]))
    require_strategy_authorization(assessment,symbol=order["symbol"],direction=order["direction"])
    positions=mt5.positions_get()
    if positions is None or len(positions):
        raise RuntimeError("One-position policy or unavailable positions")
    return MT5ExecutionService(mt5_module=mt5,enabled=True,account_policy=AccountPolicy(mode="demo",execution_enabled=True)).open_market_order(assessment=assessment,**order)
