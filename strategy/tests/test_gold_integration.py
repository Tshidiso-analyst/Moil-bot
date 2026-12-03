from types import SimpleNamespace
import pytest
from strategy.gold_trade_management import Position,advance
from backtesting.gold_model_selection import select_model
from backtesting.gold_dashboard import render
from execution.gold_demo_gate import readiness,route_demo

def test_partial_and_break_even():
    p=Position(1,100,98,98,106)
    q,e=advance(p,100,103,99,102)
    assert e==[("partial",102,0.5)]
    assert q.stop==100 and q.remaining==.5
    q,e=advance(q,102,103,99,100)
    assert q is None and e==[("stop",100,.5)]

def test_stop_first():
    q,e=advance(Position(1,100,98,98,106),100,107,97,103)
    assert q is None and e==[("stop",98,1.)]

def test_selection_ignores_test_for_ranking():
    result=select_model({"a":[(1,2,1),(4,5,2),(7,8,-3)],"b":[(1,2,1),(4,5,1),(7,8,10)]},3,6,minimum=1)
    assert result["model"]=="a"
    assert result["test"]["expectancy"]==-3
    assert not result["execution_ready"]

def test_dashboard_escapes_model():
    assert "&lt;script&gt;" in render({"models":{"<script>":{}}})

def test_gate_refuses_even_positive_metrics():
    report={"selection":{"status":"research_only","model":"a",**{k:{"count":100,"expectancy":1} for k in ("train","validation","test")}}}
    assert readiness(report)["research_metrics_pass"]
    assert not readiness(report)["execution_ready"]

@pytest.mark.parametrize("mode",[0,2])
def test_route_never_sends_unvalidated(mode):
    mt5=SimpleNamespace(ACCOUNT_TRADE_MODE_DEMO=0,account_info=lambda:SimpleNamespace(trade_mode=mode,trade_allowed=True,trade_expert=True))
    with pytest.raises(RuntimeError):
        route_demo(mt5,{},None,{},enabled=True)
