"""Experimental XAUUSD sweep, displacement and FVG retest model.
Research only. Input must contain completed candles in chronological order.
"""
from dataclasses import dataclass
import math

@dataclass(frozen=True)
class Setup:
    side: str
    entry: float
    stop: float
    target: float
    sweep_index: int
    confirmation_index: int

def detect_setup(bars, bias, lookback=20, expiry=12):
    if bias not in ("bullish", "bearish"):
        return None
    if lookback < 3 or expiry < 3:
        raise ValueError("Invalid model parameters")
    rows = bars[["open", "high", "low", "close"]].to_numpy(dtype=float)
    if len(rows) < lookback + 4:
        return None
    for o,h,l,c in rows:
        if not all(math.isfinite(x) and x > 0 for x in (o,h,l,c)) or h < max(o,c,l) or l > min(o,c):
            raise ValueError("Invalid OHLC")
    end = len(rows)-1
    long = bias == "bullish"
    for s in range(end-3, max(lookback-1,end-expiry-1), -1):
        prior = rows[s-lookback:s]
        o,h,l,c = rows[s]
        level = min(prior[:,2]) if long else max(prior[:,1])
        if not (l < level < c if long else h > level > c):
            continue
        stop = l if long else h
        structure = max(rows[s-3:s,1]) if long else min(rows[s-3:s,2])
        typical = sorted(prior[:,1]-prior[:,2])[lookback//2]
        for k in range(s+2,end):
            a,b,d = rows[k-2:k+1]
            lower,upper = (a[1],d[2]) if long else (d[1],a[2])
            if upper <= lower or abs(b[3]-b[0]) < typical:
                continue
            if not (b[3]>b[0] and d[3]>structure if long else b[3]<b[0] and d[3]<structure):
                continue
            if any((r[2]<=stop if long else r[1]>=stop) for r in rows[s+1:end+1]):
                continue
            if any(r[2]<=upper and r[1]>=lower for r in rows[k+1:end]):
                continue
            o,h,l,c=rows[end]
            if not (l<=upper and h>=lower and c>upper and c>o if long else h>=lower and l<=upper and c<lower and c<o):
                continue
            risk=abs(c-stop)
            if risk>0 and (c>stop if long else c<stop):
                return Setup("buy" if long else "sell",float(c),float(stop),float(c+2*risk if long else c-2*risk),s,k)
    return None
