"""Select only on training/validation; report test separately. No authorization."""
import math

def metrics(values):
    values=list(values)
    if any(not math.isfinite(x) for x in values):
        raise ValueError("Nonfinite return")
    gains=sum(max(x,0) for x in values)
    losses=sum(max(-x,0) for x in values)
    return {"count":len(values),"expectancy":sum(values)/len(values) if values else None,"profit_factor":gains/losses if losses else None}

def select_model(models, validation_start, test_start, minimum=50):
    """models maps name to nonoverlapping (entry_time, exit_time, net_R) tuples."""
    if validation_start>=test_start or minimum<1:
        raise ValueError("Invalid split")
    candidates=[]
    for name,rows in models.items():
        rows=sorted(rows)
        if any(a>=b for a,b,_ in rows) or any(rows[i][0]<rows[i-1][1] for i in range(1,len(rows))):
            raise ValueError("Overlapping or invalid trades")
        train=metrics(r for a,b,r in rows if b<validation_start)
        val=metrics(r for a,b,r in rows if a>=validation_start and b<test_start)
        if all(m["count"]>=minimum and m["expectancy"]>0 for m in (train,val)):
            candidates.append((val["expectancy"],name,train,val))
    if not candidates:
        return {"status":"no_qualified_model","execution_ready":False}
    _,name,train,val=max(candidates,key=lambda x:(x[0],x[1]))
    test=metrics(r for a,b,r in models[name] if a>=test_start)
    return {"status":"research_only","model":name,"train":train,"validation":val,"test":test,"execution_ready":False}
