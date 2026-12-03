"""Pure research trade management; no broker calls."""
from dataclasses import dataclass, replace
import math

@dataclass(frozen=True)
class Position:
    side: int
    entry: float
    initial_stop: float
    stop: float
    target: float
    remaining: float=1.0
    partial_taken: bool=False

def advance(p, open_price, high, low, close, trailing_level=None):
    """Process executable-side OHLC; stop first; stop changes apply next bar.
    Returns updated position (or None) and fractional exit events.
    """
    if p.side not in (-1,1) or not all(math.isfinite(v) for v in (p.entry,p.initial_stop,p.stop,p.target,open_price,high,low,close,p.remaining)):
        raise ValueError("Invalid position or candle")
    risk=p.side*(p.entry-p.initial_stop)
    if risk<=0 or not 0<p.remaining<=1 or p.side*(p.target-p.entry)<=0 or high<max(open_price,close,low) or low>min(open_price,close):
        raise ValueError("Invalid geometry")
    stopped=low<=p.stop if p.side==1 else high>=p.stop
    if stopped:
        price=min(open_price,p.stop) if p.side==1 else max(open_price,p.stop)
        return None,[("stop",price,p.remaining)]
    reached=high>=p.target if p.side==1 else low<=p.target
    if reached:
        return None,[("target",p.target,p.remaining)]
    events=[]
    partial=p.entry+p.side*risk
    if not p.partial_taken and p.side*(p.target-partial)>0 and (high>=partial if p.side==1 else low<=partial):
        amount=p.remaining/2
        events.append(("partial",partial,amount))
        p=replace(p,remaining=p.remaining-amount,partial_taken=True,stop=max(p.stop,p.entry) if p.side==1 else min(p.stop,p.entry))
    if p.partial_taken and trailing_level is not None and math.isfinite(trailing_level) and p.side*(close-trailing_level)>0 and p.side*(trailing_level-p.stop)>0:
        p=replace(p,stop=trailing_level)
    return p,events
