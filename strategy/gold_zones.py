"""Operational research definitions, not validated ICT rules."""
def detect_zones(frame):
    rows=frame[["open","high","low","close"]].to_numpy(dtype=float)
    zones=[]
    for i in range(20,len(rows)):
        o,h,l,c=rows[i]
        typical=sorted(rows[i-20:i,1]-rows[i-20:i,2])[10]
        if abs(c-o)<typical or typical<=0:
            continue
        bullish=c>o and c>max(rows[i-5:i,1])
        bearish=c<o and c<min(rows[i-5:i,2])
        if not (bullish or bearish):
            continue
        for j in range(i-1,max(-1,i-6),-1):
            a,b,d,e=rows[j]
            if (bullish and e<a) or (bearish and e>a):
                side="bullish" if bullish else "bearish"
                zone={"side":side,"kind":"demand" if bullish else "supply","low":float(d),"high":float(b),"origin":j,"confirmed":i,"state":"active","touches":0,"breaker_index":None}
                for k in range(i+1,len(rows)):
                    _,hi,lo,close=rows[k]
                    if zone["state"]=="active":
                        if (close<d if bullish else close>b):
                            zone.update(state="breaker_candidate",breaker_index=k,side="bearish" if bullish else "bullish")
                        elif lo<=b and hi>=d:
                            zone["touches"]+=1
                    elif zone["state"]=="breaker_candidate":
                        if (close>b if bullish else close<d):
                            zone["state"]="invalidated"
                            break
                        if lo<=b and hi>=d and (close<d if bullish else close>b):
                            zone["state"]="breaker_retested"
                    elif zone["state"]=="breaker_retested" and (close>b if bullish else close<d):
                        zone["state"]="invalidated"
                        break
                zones.append(zone)
                break
    return zones
