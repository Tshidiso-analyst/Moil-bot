"""Research-only integrated gold analysis."""
from strategy.gold_narrative import build_narrative
from strategy.gold_zones import detect_zones
from strategy.sequential_smc import detect_setup
from dataclasses import asdict

def analyse_gold(symbol,datasets):
    report=build_narrative(symbol,datasets)
    frames=report["frames"]
    if not {"W1","D1","H4","H1","M15","M5","M1"}.issubset(frames):
        raise ValueError("All seven timeframes required")
    for tf,df in datasets.items():
        frames[tf]["zones"]=detect_zones(df)[-30:]
    bias=report["bias"]
    if any(frames[tf]["bias"] not in (bias,"neutral") for tf in ("W1","D1")):
        bias="neutral"
    report["bias"]=bias
    for scenario in report["scenarios"]:
        scenario["aligned"]=scenario["side"]==bias
    report["entry_candidates"]={}
    for tf in ("M5","M1"):
        setup=detect_setup(datasets[tf].tail(40),bias)
        report["entry_candidates"][tf]=asdict(setup) if setup else None
    report["execution_ready"]=False
    return report
