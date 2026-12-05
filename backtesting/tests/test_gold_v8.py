"""Regression tests for causal and structure-driven exits."""
import unittest
import numpy as np
import pandas as pd
from backtesting.gold_v8 import replay, structure_events

SPECS=dict(zar_per_price_unit_per_lot=100,commission_zar_per_lot_per_side=0,
           slippage=.01,min_lot=.01,lot_step=.01,max_lot=200)

def run_case(side=1, *, event_at=None, trail_at=None, target_at=None,
             new_zone_at=None, stop_at=None, n=85, virtual=True, specs=SPECS):
    d=pd.DataFrame(dict(open=100.,high=100.2,low=99.8,close=100.,spread=20),
                   index=pd.date_range("2026-09-01 08:00",periods=n,freq="min",tz="UTC"))
    if target_at is not None:
        d.iloc[target_at,d.columns.get_loc("high" if side==1 else "low")]=104.5 if side==1 else 95.5
    if stop_at is not None:
        d.iloc[stop_at,d.columns.get_loc("low" if side==1 else "high")]=98.5 if side==1 else 101.5
    sig=np.zeros(n,dtype=int); sig[0]=side
    plans=[None]*n; plans[1]=(side,100-side,100+side*4)
    zones=[[] for _ in range(n)]
    if new_zone_at is not None:
        zones[new_zone_at]=[dict(side="bearish" if side==1 else "bullish",low=101.5 if side==1 else 98.2,high=101.8 if side==1 else 98.5)]
    events=np.zeros(n,dtype=int); protected=np.full(n,np.nan)
    if event_at is not None: events[event_at]=-side
    if trail_at is not None:
        events[trail_at]=side; protected[trail_at]=99.85 if side==1 else 100.15
    return replay(d,sig,np.ones(n),specs,500,virtual,1.5,(plans,zones),(events,protected))

class TestGoldV8(unittest.TestCase):
    def test_hold_beyond_hour_both_directions(self):
        for side in (1,-1):
            r=run_case(side,target_at=75)
            t=r["trades"][0]
            self.assertEqual(t["reason"],"supply_order_block" if side==1 else "demand_order_block")
            self.assertGreater(t["holding_minutes"],60)
            self.assertGreater(t["pnl"],0)
            self.assertEqual(r["held_over_one_hour"],1)
    def test_bos_exits_next_open(self):
        for side in (1,-1):
            t=run_case(side,event_at=65)["trades"][0]
            self.assertEqual(t["reason"],"opposing_break_of_structure")
            self.assertEqual(t["holding_minutes"],65)
    def test_trailing_only_after_confirmed_event(self):
        for side in (1,-1):
            t=run_case(side,trail_at=65)["trades"][0]
            self.assertEqual(t["reason"],"structural_trailing_stop")
            self.assertEqual(t["holding_minutes"],66)
            self.assertGreater(side*(t["final_stop"]-t["initial_stop"]),0)
    def test_stop_first_ambiguous(self):
        t=run_case(target_at=75,stop_at=75)["trades"][0]
        self.assertEqual(t["reason"],"protective_stop")
    def test_new_opposing_zone_tightens_target(self):
        for side in (1,-1):
            t=run_case(side,new_zone_at=70,target_at=75)["trades"][0]
            self.assertEqual(t["target_updates"],1)
            self.assertLess(side*(t["final_target"]-t["initial_target"]),0)
    def test_end_of_history_is_not_strategy_exit(self):
        t=run_case()["trades"][0]
        self.assertEqual(t["reason"],"end_of_history")
        self.assertGreater(t["holding_minutes"],60)
    def test_broker_risk_cap(self):
        r=run_case(virtual=False,specs=dict(SPECS,zar_per_price_unit_per_lot=1744))
        self.assertEqual(r["closed"],0)
        self.assertEqual(r["rejected"],{"minimum_lot_risk":1})
    def test_structure_is_prefix_invariant(self):
        c=np.array([100,101,103,101,100,99,100,101,104,103,102,101,100,98],float)
        d=pd.DataFrame(dict(high=c+.1,low=c-.1,close=c),index=pd.date_range("2026-09-01",periods=len(c),freq="min",tz="UTC"))
        e,p=structure_events(d)
        self.assertEqual(e[8],1)
        self.assertAlmostEqual(p[8],98.9)
        for n in range(1,len(d)+1):
            ee,pp=structure_events(d.iloc[:n])
            np.testing.assert_array_equal(ee,e[:n])
            np.testing.assert_allclose(pp,p[:n],equal_nan=True)

if __name__=="__main__":
    unittest.main()
