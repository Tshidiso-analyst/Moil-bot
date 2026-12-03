import pandas as pd
import pytest
from strategy.sequential_smc import detect_setup

def candles():
    return pd.DataFrame(
        [[2000,2001,1999,2000]]*20+
        [[2000,2001,1998,2000],
         [2000,2005,2000,2005],
         [2005,2006,2003,2005],
         [2004,2005,2002,2004.5]],
        columns=["open","high","low","close"])

def test_bullish_sequence():
    result=detect_setup(candles(),"bullish")
    assert result is not None
    assert result.side=="buy"
    assert result.stop==1998
    assert result.target==2017.5

def test_bearish_sequence():
    frame=candles()
    mirror=4000-frame
    mirror["high"]=4000-frame["low"]
    mirror["low"]=4000-frame["high"]
    result=detect_setup(mirror,"bearish")
    assert result is not None
    assert result.side=="sell"
    assert result.stop==2002

def test_neutral():
    assert detect_setup(candles(),"neutral") is None

def test_no_retest():
    assert detect_setup(candles().iloc[:-1],"bullish") is None

def test_invalidated():
    frame=candles()
    frame.loc[23,"low"]=1997
    assert detect_setup(frame,"bullish") is None

def test_invalid_data():
    frame=candles()
    frame.loc[0,"high"]=1
    with pytest.raises(ValueError):
        detect_setup(frame,"bullish")
