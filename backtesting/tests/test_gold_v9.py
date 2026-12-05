"""Causal setup and integration regressions for V9."""
import unittest
import numpy as np
import pandas as pd
from backtesting.gold_v9 import scan_sequences,map_entries,map_structure,zone_context
from backtesting.gold_v8 import replay

def fixture(side=1,minutes=1):
    rows=[[100.,100.5,99.5,100.]]*20+[
        [100.,100.6,98.,100.3],
        [100.3,101.,100.2,100.7],
        [100.7,103.4,100.6,103.],
        [102.1,103.3,101.95,103.1],
        [103.1,107.1,103.,106.9],
    ]
    rows[16]=[100.,102.,99.7,100.2]
    a=np.array(rows)
    if side==-1:
        a=200-a[:,[0,2,1,3]]
    d=pd.DataFrame(a,columns=["open","high","low","close"],
         index=pd.date_range("2026-09-01 08:00",periods=len(a),freq=f"{minutes}min",tz="UTC"))
    d["spread"]=20
    own=dict(id=("M15","own","confirmed"),timeframe="M15",side="bullish" if side==1 else "bearish",
             low=97.9 if side==1 else 101.5,high=98.5 if side==1 else 102.1)
    opp=dict(id=("H1","opp","confirmed"),timeframe="H1",side="bearish" if side==1 else "bullish",
             low=107. if side==1 else 92.5,high=107.5 if side==1 else 93.)
    # Target sufficiently far for the wide sweep stop in integrated test.
    opp.update(low=116.,high=117.) if side==1 else opp.update(low=83.,high=84.)
    return d,[[own,opp] for _ in d.index],np.full(len(d),side)

class TestGoldV9(unittest.TestCase):
    def test_ordered_bullish_and_bearish(self):
        for side in (1,-1):
            d,z,b=fixture(side)
            seq,c=scan_sequences(d,z,b)
            self.assertEqual(len(seq),1)
            self.assertEqual((seq[0]["side"],seq[0]["sweep"],seq[0]["bos"],seq[0]["retest"]),(side,20,22,23))
            self.assertEqual(seq[0]["decision_time"],d.index[24])
            self.assertEqual(c["confirmed_retests"],1)
    def test_no_entry_before_retest_and_prefix_invariant(self):
        d,z,b=fixture()
        whole,_=scan_sequences(d,z,b)
        for n in range(1,len(d)+1):
            seq,_=scan_sequences(d.iloc[:n],z[:n],b[:n])
            self.assertEqual(seq,[p for p in whole if p["retest"]<n])
    def test_requires_known_zone_and_bias(self):
        d,z,b=fixture()
        z[20]=[]
        self.assertFalse(scan_sequences(d,z,b)[0])
        d,z,b=fixture()
        self.assertFalse(scan_sequences(d,z,-b)[0])
        self.assertEqual(len(scan_sequences(d,z,-b,aligned=False)[0]),1)
    def test_invalidated_and_first_touch(self):
        d,z,b=fixture()
        d.iloc[21,d.columns.get_loc("low")]=97.8
        self.assertFalse(scan_sequences(d,z,b)[0])
        d,z,b=fixture()
        d.iloc[23,d.columns.get_loc("close")]=101.99
        self.assertFalse(scan_sequences(d,z,b)[0])
    def test_gap_resets_pending(self):
        d,z,b=fixture()
        d.index=d.index[:22].append(d.index[22:]+pd.Timedelta(minutes=1))
        self.assertFalse(scan_sequences(d,z,b)[0])
    def test_entry_rechecks_zone_and_target(self):
        d,z,b=fixture()
        seq,_=scan_sequences(d,z,b)
        sig,plans,details,counts=map_entries(d,seq,z)
        self.assertEqual(sig[23],1)
        self.assertEqual(plans[24],(1,97.89,116.))
        self.assertEqual(counts["mapped_entries"],1)
        z[24]=[z[24][1]]
        self.assertEqual(map_entries(d,seq,z)[3]["zone_invalid_at_entry"],1)
    def test_integrated_replay(self):
        for side in (1,-1):
            d,z,b=fixture(side)
            seq,_=scan_sequences(d,z,b)
            sig,plans,details,_=map_entries(d,seq,z)
            # Use a sufficiently distant opposing zone and let it hit later.
            end=d.index[-1]+pd.Timedelta(minutes=1)
            row=[107.,116.5,106.,116.,20] if side==1 else [93.,94.,83.5,84.,20]
            d.loc[end]=row
            z.append(z[-1])
            plans.append(None); sig=np.append(sig,0)
            specs=dict(zar_per_price_unit_per_lot=100,commission_zar_per_lot_per_side=0,
                       slippage=.01,min_lot=.01,lot_step=.01,max_lot=200)
            r=replay(d,sig,np.ones(len(d)),specs,500,True,1.5,(plans,z))
            self.assertEqual(r["closed"],1)
            trade=r["trades"][0]
            self.assertEqual(trade["reason"],"supply_order_block" if side==1 else "demand_order_block")
            self.assertGreater(trade["pnl"],0)
            self.assertLessEqual(trade["planned_risk"],5.0000001)
    def test_m5_event_only_available_at_close(self):
        c=np.array([100,101,103,101,100,99,100,101,104,103,102,101,100,98],float)
        bars=pd.DataFrame(dict(high=c+.1,low=c-.1,close=c),index=pd.date_range("2026-09-01",periods=len(c),freq="5min",tz="UTC"))
        m1=pd.DataFrame(index=pd.date_range(bars.index[0],periods=len(c)*5,freq="min"))
        e,p=map_structure(m1,bars,5)
        self.assertEqual(e[44],1)
        self.assertAlmostEqual(p[44],98.9)
        self.assertEqual(np.count_nonzero(e[:44]),0)
    def test_m5_entry_next_m1_open(self):
        d,z,b=fixture(minutes=5)
        seq,_=scan_sequences(d,z,b,minutes=5)
        m1=pd.DataFrame(index=pd.date_range(d.index[0],d.index[-1],freq="min"))
        sig,plans,details,_=map_entries(m1,seq,[z[-1]]*len(m1))
        self.assertEqual(sig[119],1)
        self.assertEqual(plans[120][0],1)
    def test_htf_future_bar_excluded(self):
        d,z,b=fixture()
        # 50 H1 and M15 bars, last bar's close must not change bias before close.
        h=pd.DataFrame(dict(open=100.,high=101.,low=99.,close=100.),
            index=pd.date_range("2026-08-30",periods=51,freq="h",tz="UTC"))
        h.iloc[-1]=[100.,110.,99.,109.]
        m=h.copy()
        t=h.index[-1]+pd.Timedelta(minutes=59)
        _,bias=zone_context(pd.DatetimeIndex([t,t+pd.Timedelta(minutes=1)]),[("H1",60,h)])
        self.assertEqual(list(bias),[0,1])

if __name__=="__main__":
    unittest.main()
