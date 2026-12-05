"""Forex Factory weekly calendar archive and XAUUSD event reaction research.

Read-only market research. No orders, no credential collection, no scraping
of the HTML calendar. Use the public weekly export with a shared rate limit.
"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import statistics
import zlib
import time
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
UTC = timezone.utc
NY = ZoneInfo("America/New_York")
DEFAULT_DB = "market_data/calendar/forex_factory.sqlite"
MIN_REFRESH = 900
MAX_AGE = 90 * 60
WINDOW = 30


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timezone-aware datetime required")
    return value.astimezone(UTC)


def week(value):
    local = utc(value).astimezone(NY)
    start = local.date() - timedelta(days=(local.weekday()+1)%7)
    return start.isoformat()


def _field(row,key):
    v=row.get(key)
    value="" if v is None else str(v).strip()
    return "" if value.lower() in ("n/a","-","--","null") else value


def normalize(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Empty or invalid calendar export")
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid calendar event")
        name = str(row.get("title") or "").strip()
        currency = str(row.get("country") or "").strip().upper()
        impact = str(row.get("impact") or "").strip().lower()
        if not name or len(currency)!=3 or not currency.isalpha() or impact not in ("high","medium","low","holiday","none","non-economic"):
            raise ValueError("Unrecognized calendar schema")
        scheduled = utc(row["date"])
        local = scheduled.astimezone(NY)
        # Midnight can be a placeholder for tentative/all-day release times.
        uncertain = (local.hour==local.minute==local.second==0 or
                     str(row.get("time","")).lower().strip() in ("tentative","all day","tbd"))
        event = dict(title=name,currency=currency,impact=impact,
                     scheduled=scheduled.isoformat(),uncertain=uncertain,
                     forecast=_field(row,"forecast"),previous=_field(row,"previous"),
                     actual=_field(row,"actual"))
        key = (currency,name,scheduled.isoformat())
        if key in result and result[key]!=event:
            raise ValueError("Conflicting duplicate calendar event")
        result[key]=event
    return sorted(result.values(),key=lambda e:(e["scheduled"],e["currency"],e["title"]))


def fetch_week():
    req=Request(URL,headers={"User-Agent":"Moil-bot-calendar-research/1.0","Accept":"application/json"})
    with urlopen(req,timeout=20) as response:
        raw=response.read(2_000_001)
    if len(raw)>2_000_000:
        raise ValueError("Calendar response too large")
    return json.loads(raw.decode("utf-8-sig"))


class Archive:
    def __init__(self, path=DEFAULT_DB):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS attempts(
                observed REAL PRIMARY KEY, status TEXT NOT NULL, error TEXT);
              CREATE TABLE IF NOT EXISTS snapshots(
                observed REAL PRIMARY KEY, week TEXT NOT NULL, events BLOB NOT NULL);
            """)

    def connect(self):
        return sqlite3.connect(self.path,timeout=15)

    def refresh(self, *, fetch=fetch_week, now=None):
        """Reserve an attempt before network IO, including failed attempts."""
        when=utc(now or datetime.now(UTC))
        ts=when.timestamp()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            last=db.execute("SELECT MAX(observed) FROM attempts").fetchone()[0]
            if last is not None and ts-last < MIN_REFRESH:
                return {"status":"rate_limited_or_cached"}
            db.execute("INSERT INTO attempts VALUES (?, 'pending', NULL)",(ts,))
        try:
            events=normalize(fetch())
            observed=when if now is not None else datetime.now(UTC)
            # A rolled-over feed or a response with no current-week rows is
            # not valid evidence that the schedule is empty.
            if not any(week(utc(e["scheduled"]))==week(observed) for e in events):
                raise ValueError("No current-week calendar rows")
            with self.connect() as db:
                db.execute("INSERT INTO snapshots VALUES (?,?,?)",
                           (observed.timestamp(),week(observed),zlib.compress(json.dumps(events).encode("utf-8"))))
                db.execute("UPDATE attempts SET status='ok' WHERE observed=?",(ts,))
            return {"status":"updated","events":len(events),"observed":observed.isoformat()}
        except Exception as exc:
            with self.connect() as db:
                db.execute("UPDATE attempts SET status='failed',error=? WHERE observed=?",
                           (str(exc)[:300],ts))
            return {"status":"failed","error":str(exc)[:300]}

    def snapshots(self, as_of):
        with self.connect() as db:
            records=db.execute("SELECT observed,week,events FROM snapshots WHERE observed<=? ORDER BY observed",(utc(as_of).timestamp(),)).fetchall()
        decoded={}
        result=[]
        for t,w,e in records:
            if e not in decoded:
                decoded[e]=json.loads(zlib.decompress(e))
            result.append((datetime.fromtimestamp(t,UTC),w,decoded[e]))
        return result

    def status(self,when):
        """Fast current status without loading the entire historical archive."""
        when=utc(when)
        with self.connect() as db:
            row=db.execute("SELECT observed,week,events FROM snapshots WHERE observed<=? ORDER BY observed DESC LIMIT 1",(when.timestamp(),)).fetchone()
            attempt=db.execute("SELECT observed,status FROM attempts WHERE observed<=? ORDER BY observed DESC LIMIT 1",(when.timestamp(),)).fetchone()
        snapshots=[(datetime.fromtimestamp(row[0],UTC),row[1],json.loads(zlib.decompress(row[2])))] if row else []
        return Timeline(snapshots,[attempt] if attempt else []).status(when)

    def timeline(self, as_of):
        """Read once for historical replay; every decision is point-in-time."""
        with self.connect() as db:
            attempts=db.execute("SELECT observed,status FROM attempts WHERE observed<=? ORDER BY observed",(utc(as_of).timestamp(),)).fetchall()
        return Timeline(self.snapshots(as_of),attempts)


class Timeline:
    def __init__(self,snapshots,attempts):
        from bisect import bisect_right
        self.bisect=bisect_right
        self.snapshots=snapshots
        self.attempts=attempts
        self.times=[s[0].timestamp() for s in snapshots]
        self.atimes=[a[0] for a in attempts]

    def snapshot_at(self,when):
        when=utc(when)
        i=self.bisect(self.times,when.timestamp())-1
        if i<0:
            return None
        observed,w,events=self.snapshots[i]
        if w!=week(when) or (when-observed).total_seconds()>MAX_AGE:
            return None
        # If a later attempt has not produced a snapshot yet, don't
        # interpret an older successful response as a fresh one.
        j=self.bisect(self.atimes,when.timestamp())-1
        if j>=0 and self.attempts[j][0]>observed.timestamp():
            return None
        return observed,events

    def status(self,when):
        when=utc(when)
        snap=self.snapshot_at(when)
        if snap is None:
            return {"allowed":False,"reason":"calendar_unknown_or_stale","events":[]}
        observed,events=snap
        if week(when-timedelta(minutes=WINDOW))!=week(when+timedelta(minutes=WINDOW)):
            return {"allowed":False,"reason":"calendar_week_boundary","events":[]}
        blocking=[]; upcoming=[]
        for e in events:
            if e["currency"]!="USD" or e["impact"]!="high":
                continue
            at=utc(e["scheduled"])
            if when<=at<=when+timedelta(hours=24):
                upcoming.append(e)
            if (abs((at-when).total_seconds())<=WINDOW*60 or
                    (e["uncertain"] and at.astimezone(NY).date()==when.astimezone(NY).date())):
                blocking.append(e)
        return {"allowed":not blocking,"reason":"high_impact_usd_window" if blocking else "calendar_clear",
                "observed":observed.isoformat(),"events":blocking,"upcoming_24h":upcoming}


def reaction_study(archive,bars_path,as_of=None):
    """Measure completed post-event price moves, never infer trade profitability.

    Requires a fresh pre-release snapshot, exact minute bars and contiguous
    windows. Release actual is optional and remains an observed-after-release
    field, never a predictor for entries before release.
    """
    import pandas as pd
    import numpy as np
    now=utc(as_of or datetime.now(UTC))
    timeline=archive.timeline(now)
    snaps=timeline.snapshots
    events={}
    for observed,_,rows in snaps:
        for e in rows:
            t=utc(e["scheduled"])
            if (e["currency"]=="USD" and e["impact"] in ("high","medium")
                    and not e["uncertain"] and observed<t<=now):
                events[(e["currency"],e["title"],e["scheduled"])]=e
    d=pd.read_csv(bars_path)
    d["timestamp"]=pd.to_datetime(d.timestamp,utc=True)
    d=d.sort_values("timestamp").set_index("timestamp")
    v=d[["open","high","low","close"]].to_numpy(dtype=float)
    if (d.index.hasnans or d.index.has_duplicates or not np.isfinite(v).all()
            or (v<=0).any() or (v[:,1]<v[:,[0,2,3]].max(axis=1)).any()
            or (v[:,2]>v[:,[0,3]].min(axis=1)).any()):
        raise ValueError("Invalid gold history")
    rows=[]; skipped=defaultdict(int)
    for key,e in sorted(events.items(),key=lambda kv:kv[0][2]):
        release=utc(e["scheduled"])
        before=timeline.snapshot_at(release-timedelta(microseconds=1))
        if before is None:
            skipped["no_fresh_pre_release_snapshot"]+=1;continue
        match=next((r for r in before[1] if (r["currency"],r["title"],r["scheduled"])==key),None)
        if match is None:
            skipped["rescheduled_or_removed"]+=1;continue
        if release.second or release.microsecond:
            skipped["non_minute_release"]+=1;continue
        t=pd.Timestamp(release)
        j=int(d.index.searchsorted(t))
        if j==0 or j>=len(d) or d.index[j]!=t or d.index[j-1]!=t-pd.Timedelta(minutes=1):
            skipped["missing_event_candles"]+=1;continue
        baseline=float(d.close.iloc[j-1])
        row=dict(title=e["title"],impact=e["impact"],scheduled=e["scheduled"],
                 pre_release_snapshot=before[0].isoformat(),forecast=match["forecast"],
                 previous=match["previous"],actual=None,actual_observed=None,windows={})
        # Weekly export may omit actual entirely. Capture it only if present.
        for observed,_,records in snaps:
            if observed<release or observed>release+timedelta(days=1):
                continue
            actual=next((r["actual"] for r in records if
                         (r["currency"],r["title"],r["scheduled"])==key and r["actual"]!=""),None)
            if actual is not None:
                row.update(actual=actual,actual_observed=observed.isoformat());break
        for n in (5,15,30,60):
            if release+timedelta(minutes=n)>now or j+n>len(d):
                continue
            window=d.iloc[j:j+n]
            if window.index[-1]!=t+pd.Timedelta(minutes=n-1):
                continue
            move=float(window.close.iloc[-1])-baseline
            row["windows"][str(n)]=dict(change_price=move,return_pct=100*move/baseline,
                 range_price=float(window.high.max()-window.low.min()))
        if row["windows"]:
            rows.append(row)
        else:
            skipped["no_completed_contiguous_window"]+=1
    # Keep simultaneous releases visible; their reactions are not independent.
    clusters=defaultdict(int)
    for row in rows: clusters[row["scheduled"]]+=1
    groups=defaultdict(list)
    for row in rows:
        row["simultaneous_releases"]=clusters[row["scheduled"]]
        for n,m in row["windows"].items(): groups[(row["title"],n)].append(m)
    summary=[dict(title=title,minutes=int(n),count=len(ms),
                  median_abs_change=statistics.median(abs(m["change_price"]) for m in ms),
                  median_range=statistics.median(m["range_price"] for m in ms),
                  up_fraction=sum(m["change_price"]>0 for m in ms)/len(ms))
             for (title,n),ms in sorted(groups.items())]
    return dict(status="research_only",as_of=now.isoformat(),events=len(rows),
                actual_available=sum(r["actual"] is not None for r in rows),
                skipped=dict(skipped),summary=summary,reactions=rows,
                note="Descriptive event study, not forecasts or trade returns. Simultaneous releases are confounded; no causality or automatic strategy deployment.")


def cycle(directory, db=DEFAULT_DB, out="forex_factory_research.json"):
    archive=Archive(db)
    refresh=archive.refresh()
    now=datetime.now(UTC)
    status=archive.status(now)
    report=reaction_study(archive,Path(directory)/"XAUUSD_M1.csv",now)
    # Atomic report replacement, no broker actions.
    import tempfile
    path=Path(out);path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=path.parent,delete=False) as f:
        tmp=Path(f.name);json.dump(dict(report,refresh=refresh,calendar=status),f,indent=2)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return {"refresh":refresh,"calendar":status,"events_learned":report["events"],
            "actual_available":report["actual_available"],"report":str(path)}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="market_data/scalping")
    p.add_argument("--db",default=DEFAULT_DB)
    p.add_argument("--out",default="forex_factory_research.json")
    p.add_argument("--interval",type=int,default=1800)
    p.add_argument("--watch",action="store_true")
    a=p.parse_args()
    if a.interval<MIN_REFRESH: p.error("Calendar interval must be at least 900 seconds")
    try:
        while True:
            try:
                print(json.dumps(cycle(a.directory,a.db,a.out),indent=2),flush=True)
            except Exception as exc:
                if not a.watch: raise
                print(f"Calendar research failed: {exc}",flush=True)
            if not a.watch: break
            time.sleep(a.interval)
    except KeyboardInterrupt:
        pass


if __name__=="__main__":
    main()
