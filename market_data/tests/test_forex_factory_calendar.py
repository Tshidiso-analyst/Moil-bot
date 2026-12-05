import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from market_data.forex_factory_calendar import Archive, normalize, reaction_study
from backtesting.gold_v9 import filter_news

UTC=timezone.utc
RELEASE=datetime(2026,12,2,13,30,tzinfo=UTC)
BEFORE=RELEASE-timedelta(minutes=40)

def event(**updates):
    e=dict(title="Non-Farm Employment Change",country="USD",
           date="2026-12-02T08:30:00-05:00",impact="High",
           forecast="100K",previous="90K")
    e.update(updates)
    return e

class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.path=Path(self.tmp.name)
        self.a=Archive(self.path/"calendar.sqlite")
        self.addCleanup(self.tmp.cleanup)
    def test_normalization_timezone_and_missing_actual(self):
        e=normalize([event()])[0]
        self.assertEqual(e["scheduled"],RELEASE.isoformat())
        self.assertEqual(e["actual"],"")
        self.assertEqual(normalize([event(forecast=0)])[0]["forecast"],"0")
        with self.assertRaises(ValueError):
            normalize([event(date="2026-12-02T08:30:00")])
        with self.assertRaises(ValueError):
            normalize([])
    def test_no_future_calendar_snapshot(self):
        self.a.refresh(fetch=lambda:[event()],now=BEFORE)
        t=self.a.timeline(RELEASE)
        self.assertFalse(t.status(BEFORE-timedelta(seconds=1))["allowed"])
        self.assertTrue(t.status(BEFORE)["allowed"])
        self.assertEqual(t.status(RELEASE)["reason"],"high_impact_usd_window")
        self.assertEqual(self.a.status(RELEASE)["reason"],"high_impact_usd_window")
        self.assertFalse(t.status(RELEASE+timedelta(minutes=51))["allowed"])
    def test_revision_not_available_before_observation(self):
        self.a.refresh(fetch=lambda:[event()],now=BEFORE)
        self.a.refresh(fetch=lambda:[event(date="2026-12-02T09:30:00-05:00")],now=RELEASE-timedelta(minutes=10))
        t=self.a.timeline(RELEASE)
        self.assertEqual(t.status(RELEASE-timedelta(minutes=20))["reason"],"high_impact_usd_window")
        self.assertTrue(t.status(RELEASE)["allowed"])
    def test_rate_limit_and_fail_closed(self):
        self.assertEqual(self.a.refresh(fetch=lambda:[event()],now=BEFORE)["status"],"updated")
        self.assertEqual(self.a.refresh(fetch=lambda:[],now=BEFORE+timedelta(minutes=1))["status"],"rate_limited_or_cached")
        self.assertEqual(self.a.refresh(fetch=lambda:[],now=BEFORE+timedelta(minutes=20))["status"],"failed")
        self.assertFalse(self.a.status(BEFORE+timedelta(minutes=21))["allowed"])
        self.assertTrue(self.a.status(BEFORE+timedelta(minutes=1))["allowed"])
    def test_wrong_week_and_tentative(self):
        self.assertEqual(self.a.refresh(fetch=lambda:[event(date="2026-11-25T08:30:00-05:00")],now=BEFORE)["status"],"failed")
        self.a.refresh(fetch=lambda:[event(date="2026-12-02T00:00:00-05:00")],now=RELEASE)
        self.assertEqual(self.a.status(RELEASE)["reason"],"high_impact_usd_window")
    def test_medium_usd_or_high_eur_not_blocked(self):
        self.a.refresh(fetch=lambda:[event(impact="Medium"),event(country="EUR")],now=BEFORE)
        self.assertTrue(self.a.status(RELEASE)["allowed"])
    def test_reaction_study_only_completed_windows(self):
        self.a.refresh(fetch=lambda:[event()],now=BEFORE)
        self.a.refresh(fetch=lambda:[event(actual="105K",forecast="111K")],now=RELEASE+timedelta(minutes=15))
        idx=pd.date_range(RELEASE-timedelta(minutes=1),periods=61,freq="min")
        c=3650+np.arange(len(idx))*.1
        d=pd.DataFrame(dict(timestamp=idx,open=c,high=c+.1,low=c-.1,close=c))
        path=self.path/"XAUUSD_M1.csv";d.to_csv(path,index=False)
        early=reaction_study(self.a,path,RELEASE+timedelta(minutes=10))
        self.assertEqual(early["events"],1)
        self.assertEqual(list(early["reactions"][0]["windows"]),["5"])
        self.assertIsNone(early["reactions"][0]["actual"])
        late=reaction_study(self.a,path,RELEASE+timedelta(minutes=30))
        r=late["reactions"][0]
        self.assertEqual(r["forecast"],"100K")
        self.assertEqual(r["actual"],"105K")
        self.assertEqual(set(r["windows"]),{"5","15","30"})
        self.assertAlmostEqual(r["windows"]["5"]["change_price"],.5)
        d.drop(index=3).to_csv(path,index=False)
        self.assertEqual(reaction_study(self.a,path,RELEASE+timedelta(minutes=30))["events"],0)
    def test_v9_filter_blocks_unknown_and_news_only(self):
        self.a.refresh(fetch=lambda:[event()],now=BEFORE)
        d=pd.DataFrame(index=pd.date_range(BEFORE-timedelta(minutes=2),RELEASE+timedelta(minutes=1),freq="min"))
        sig=np.zeros(len(d),dtype=int);sig[0]=1;sig[2]=-1;sig[-3]=1
        filtered,counts=filter_news(d,sig,self.a.timeline(RELEASE+timedelta(minutes=1)))
        self.assertEqual(filtered[0],0)
        self.assertEqual(filtered[2],-1)
        self.assertEqual(filtered[-3],0)
        self.assertEqual(counts,{"calendar_unknown_or_stale":1,"calendar_clear":1,"high_impact_usd_window":1})

if __name__=="__main__":
    unittest.main()
