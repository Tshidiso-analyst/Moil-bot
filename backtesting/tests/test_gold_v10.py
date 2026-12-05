from backtesting.gold_v10 import retest_plans, audit_entries
from backtesting.gold_v9 import scan_sequences,map_entries
from backtesting.tests.test_gold_v9 import fixture

SPECS=dict(zar_per_price_unit_per_lot=1725.668,commission_zar_per_lot_per_side=0,
           min_lot=.01,lot_step=.01,max_lot=200,slippage=0)

def test_retest_stop_both_sides_and_original_unchanged():
    for side in (1,-1):
        d,z,b=fixture(side)
        seq,_=scan_sequences(d,z,b)
        sig,plans,details,_=map_entries(d,seq,z)
        alt=retest_plans(d,d,plans,details)
        assert side*(alt[24][1]-plans[24][1])>0
        assert alt[24][2]==plans[24][2]
        assert abs(alt[24][1]-(d.iloc[23].low if side==1 else d.iloc[23].high)+side*.01)<1e-9
        assert alt[23] is None
        assert alt is not plans

def test_audit_geometry_and_risk_are_separate():
    d,z,b=fixture()
    seq,_=scan_sequences(d,z,b)
    sig,plans,details,_=map_entries(d,seq,z)
    a=audit_entries(d,sig,plans,SPECS)
    assert a["counts"]=={"geometry_pass":1,"minimum_lot_risk_500":1,"minimum_lot_risk_1000":1}
    alt=retest_plans(d,d,plans,details)
    q=audit_entries(d,sig,alt,SPECS)
    assert q["entries"][0]["minimum_lot_risk_zar"]<a["entries"][0]["minimum_lot_risk_zar"]
    # A narrow stop does not get accepted just because it fits the balance.
    alt[24]=(1,float(d.open.iloc[24]),116.)
    assert audit_entries(d,sig,alt,SPECS)["counts"]=={"spread_guard":1}
