"""Research-only narrative from completed, chronological bid candles."""
import math

def analyse_frame(frame):
    rows=frame[["open","high","low","close"]].to_numpy(dtype=float)
    if len(rows)<10:
        raise ValueError("At least ten completed candles required")
    for o,h,l,c in rows:
        if not all(math.isfinite(x) and x>0 for x in (o,h,l,c)) or h<max(o,l,c) or l>min(o,h,c):
            raise ValueError("Invalid OHLC")
    highs=[]; lows=[]; gaps=[]
    for i in range(2,len(rows)-2):
        if rows[i,1]>max(rows[i-2:i,1].max(),rows[i+1:i+3,1].max()):
            highs.append((i,float(rows[i,1])))
        if rows[i,2]<min(rows[i-2:i,2].min(),rows[i+1:i+3,2].min()):
            lows.append((i,float(rows[i,2])))
    for i in range(2,len(rows)):
        a,b,c=rows[i-2:i+1]
        if a[1]<c[2]:
            side,lo,hi="bullish",a[1],c[2]
        elif a[2]>c[1]:
            side,lo,hi="bearish",c[1],a[2]
        else:
            continue
        later=rows[i+1:]
        if len(later) and (later[:,2].min()<=lo if side=="bullish" else later[:,1].max()>=hi):
            continue
        gaps.append({"side":side,"low":float(lo),"high":float(hi),"index":i})
    bias="neutral"
    if len(highs)>=2 and len(lows)>=2:
        if highs[-1][1]>highs[-2][1] and lows[-1][1]>lows[-2][1]:
            bias="bullish"
        elif highs[-1][1]<highs[-2][1] and lows[-1][1]<lows[-2][1]:
            bias="bearish"
    price=float(rows[-1,3])
    above=sorted({v for _,v in highs if v>price})
    below=sorted({v for _,v in lows if v<price},reverse=True)
    return {"bias":bias,"price":price,"swing_highs":highs[-10:],"swing_lows":lows[-10:],"unfilled_fvgs":gaps[-20:],"liquidity_above":above[:5],"liquidity_below":below[:5]}

def build_narrative(symbol, datasets):
    if symbol.upper() not in ("XAUUSD","XAUUSDM"):
        raise ValueError("Gold only")
    frames={tf:analyse_frame(df) for tf,df in datasets.items()}
    if not {"H4","H1","M15"}.issubset(frames):
        raise ValueError("H4, H1 and M15 required")
    h4,h1,m15=(frames[k] for k in ("H4","H1","M15"))
    bias=h4["bias"] if h4["bias"]==h1["bias"] else "neutral"
    scenarios=[]
    for side in ("bullish","bearish"):
        zones=[g for g in m15["unfilled_fvgs"] if g["side"]==side and (g["high"]<m15["price"] if side=="bullish" else g["low"]>m15["price"])]
        zones.sort(key=lambda g:abs((g["low"]+g["high"])/2-m15["price"]))
        targets=h4["liquidity_above" if side=="bullish" else "liquidity_below"]
        scenarios.append({"side":side,"aligned":side==bias,"retest_zone":zones[0] if zones else None,"potential_target":targets[0] if targets else None,"confirmation":"Require completed lower-timeframe sweep, displacement and retest","invalidation":"Reassess if the selected zone is fully breached or higher-timeframe structure changes"})
    return {"symbol":"XAUUSD","status":"research_only","bias":bias,"frames":frames,"scenarios":scenarios,"execution_ready":False}
