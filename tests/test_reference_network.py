"""Reference network: topology, native routing, and cascade regressions."""
from pathlib import Path

import pytest

from scsim.network_config import ConfigError, build_network, load_config, run_config
from scsim.scenario_config import load_scenario, run_scenario


CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def config():
    return load_config(CONFIGS / "reference_network.yaml")


def run(name):
    return run_scenario(load_scenario(CONFIGS / "scenarios" / f"reference_{name}.yaml"))


def units(snapshot, link):
    return snapshot["links"][link]["orders_placed"][1]


def test_reference_topology():
    network = build_network(config())
    for key, value in {
        "num_of_nodes": 13, "num_of_links": 23, "num_suppliers": 3,
        "num_manufacturers": 3, "num_distributors": 3, "num_retailers": 4,
    }.items():
        assert network[key] == value
    assert len(network["demands"]) == 4
    for site in ("F1", "F2", "F3", "W1", "W2", "W3", "R1", "R2", "R3", "R4"):
        assert len(network["nodes"][site].suppliers) >= 2


def test_product_instances_are_local_to_factories():
    definition = config()
    next(node for node in definition["nodes"] if node["id"] == "F2")["product_sell_price"] = 21
    network = build_network(definition)
    first, second = (network["nodes"][site].product for site in ("F1", "F2"))
    assert first is not second
    assert first.ID == second.ID == "P1"
    assert first.sell_price == 20 and second.sell_price == 21
    assert first.raw_materials[0][0] is second.raw_materials[0][0]


def test_distributor_alias():
    definition = config()
    next(node for node in definition["nodes"] if node["id"] == "W3")["node_type"] = "distributor"
    network = run_config(definition)
    assert network["num_distributors"] == 3
    assert network["nodes"]["W3"].node_type == "distributor"
    assert network["fulfillment_received_by_customers"] == [240, 1200]


def test_control_serves_every_demand_stream_and_all_factories_produce():
    network = run("control")
    final = network["scenario_snapshots"]["after"]
    assert network["demand_by_customers"] == [240, 1200]
    assert network["fulfillment_received_by_customers"] == [240, 1200]
    assert network["lost_sales"] == [0, 0]
    for stream, total in zip(("D1", "D2", "D3", "D4"), (300, 240, 300, 360)):
        assert final["demands"][stream]["demand_placed"] == [60, total]
        assert final["demands"][stream]["fulfillment_received"] == [60, total]
    assert [final["nodes"][site]["production"] for site in ("F1", "F2", "F3")] == [720, 300, 460]
    assert units(final, "L_W2_R1") == units(final, "L_W2_R4") == 0


def test_warehouse_failover_and_recovery():
    network = run("warehouse_failure")
    phases = network["scenario_snapshots"]
    before, during, after = (phases[key] for key in ("before", "during", "after"))
    assert network["fulfillment_received_by_customers"] == [240, 1200]
    assert during["nodes"]["W1"]["status"] == "inactive"
    assert after["nodes"]["W1"]["status"] == "active"
    assert after["nodes"]["W1"]["disrupted_time"] == 20
    for retailer, backup_units in (("R1", 100), ("R4", 120)):
        primary = f"L_W1_{retailer}"
        backup = f"L_W2_{retailer}"
        assert units(before, primary) == units(during, primary)
        assert units(after, primary) > units(during, primary)
        assert units(before, backup) == 0
        assert units(during, backup) == units(after, backup) == backup_units


def test_shared_raw_material_failure_cascades_after_buffer_depletion():
    network = run("shared_material_failure")
    phases = network["scenario_snapshots"]
    assert network["fulfillment_received_by_customers"] == [210, 1034]
    assert network["lost_sales"] == [30, 166]
    assert phases["during"]["summary"]["lost_sales"] == [0, 0]
    assert phases["recovery"]["summary"]["lost_sales"] == [14, 78]
    assert phases["after"]["nodes"]["B1"]["disrupted_time"] == 30
    assert phases["after"]["nodes"]["B1"]["status"] == "active"
    for factory in ("F1", "F2", "F3"):
        link = f"L_B1_{factory}"
        assert units(phases["before"], link) == units(phases["recovery"], link)
        assert units(phases["after"], link) > units(phases["recovery"], link)
    assert phases["after"]["demands"]["D1"]["fulfillment_received"] == [46, 230]
    assert phases["after"]["demands"]["D4"]["fulfillment_received"] == [44, 264]


@pytest.mark.parametrize("name", ["control", "warehouse_failure", "shared_material_failure"])
def test_reference_repeatability(name):
    assert run(name)["scenario_snapshots"] == run(name)["scenario_snapshots"]


def test_missing_material_supplier_is_rejected_before_run():
    definition = config()
    definition["links"] = [link for link in definition["links"] if link["id"] != "L_B1_F1"]
    with pytest.raises(ConfigError, match="missing raw-material suppliers"):
        build_network(definition)


def test_factory_to_factory_input_rejected_until_backend_support():
    definition = config()
    next(link for link in definition["links"] if link["id"] == "L_A1_F1")["source"] = "F2"
    with pytest.raises(ConfigError, match="factory inputs must be raw-material suppliers"):
        build_network(definition)
