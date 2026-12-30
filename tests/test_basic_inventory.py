from scsim.experiments.basic_inventory import run_sim

def test_basic_inventory(capsys):
    network = run_sim()
    assert network["available_inv"] == 100
    assert network["demand_by_customers"] == [20, 200]
    assert network["fulfillment_received_by_customers"] == [20, 200]
    assert network["lost_sales"] == [0, 0]
    assert network["backorders"] == [0, 0]
    assert network["revenue"] == 21000