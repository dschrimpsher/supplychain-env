"""Characterization of the factory's native supplier-selection behavior."""
import pytest

from scsim.experiments.alternative_sourcing import run_sim, supplier_orders


@pytest.mark.parametrize(
    ("scenario", "selected", "unused"),
    [
        ("a1_first", "A1", "A2"),
        ("a2_first", "A2", "A1"),
        ("cost_reversed", "A1", "A2"),
    ],
)
def test_factory_supplier_selection(scenario, selected, unused):
    network = run_sim(scenario)
    assert network["num_of_nodes"] == 5
    assert network["num_of_links"] == 4
    assert network["num_manufacturers"] == 1
    assert network["num_suppliers"] == 3
    assert network["demand_by_customers"] == [20, 100]

    orders = supplier_orders(network)
    assert orders[selected][0] > 0
    assert orders[selected][1] > 0
    assert list(orders[unused]) == [0, 0]
    assert orders["B1"][0] > 0
    assert orders["B1"][1] > 0


def test_repeatability():
    first = run_sim("a1_first")
    second = run_sim("a1_first")
    assert supplier_orders(first) == supplier_orders(second)
    for key in ("demand_by_customers", "fulfillment_received_by_customers",
                "transportation_cost", "total_cost"):
        assert first[key] == second[key]
