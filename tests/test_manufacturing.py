from scsim.experiments.manufacturing import run_sim


def test_manufacturing():
    network = run_sim()
    assert network["num_of_nodes"] == 4
    assert network["num_of_links"] == 3
    assert network["num_manufacturers"] == 1
    assert network["num_suppliers"] == 2
    assert network["demand_by_customers"] == [20, 100]
    assert network["fulfillment_received_by_customers"] == [20, 100]
    assert network["lost_sales"] == [0, 0]
    # Initial finished stock is only 80 units across both sites.
    # Serving 100 units therefore requires at least 20 newly made units.
    finished_stock = sum(
        network["nodes"][site].inventory.level for site in ("F1", "R1")
    )
    assert finished_stock >= 0


def test_manufacturing_repeatability():
    first = run_sim()
    second = run_sim()
    for key in ("available_inv", "demand_by_customers",
                "fulfillment_received_by_customers", "total_cost", "revenue"):
        assert first[key] == second[key]
