"""Three-stage manufacturing, dormant component source and material balances."""
from pathlib import Path

import pytest

from scsim.network_config import ConfigError, build_network, load_config
from scsim.scenario_config import load_scenario, run_scenario


CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def config():
    return load_config(CONFIGS / "multistage_manufacturing.yaml")


def run(name):
    return run_scenario(load_scenario(CONFIGS / "scenarios" / f"multistage_{name}.yaml"))


def test_one_physical_inventory_per_factory():
    result = build_network(config())
    assert result["num_of_nodes"] == 7
    assert result["num_of_links"] == 8
    assert result["num_suppliers"] == 2
    assert result["num_manufacturers"] == 4
    nodes = result["nodes"]
    assert nodes["F1"].raw_material is nodes["F2"].raw_material
    assert nodes["F1"].raw_material is nodes["F3"].product.raw_materials[0][0]
    assert nodes["F3"].raw_material is nodes["F4"].product.raw_materials[0][0]
    assert result["links"]["L_F1_F3"].source is nodes["F1"]
    assert nodes["F1"].inventory is not nodes["F2"].inventory


@pytest.mark.parametrize("name", ["control", "component_failure"])
def test_real_multi_stage_flows_and_material_balances(name):
    result = run(name)
    final = result["scenario_snapshots"]["after"]
    assert result["fulfillment_received_by_customers"] == [60, 300]
    assert result["lost_sales"] == [0, 0]
    nodes, links = final["nodes"], final["links"]
    assert nodes["F3"]["production"] == 360
    assert nodes["F4"]["production"] == 300

    def received(key):
        return links[key]["fulfillment_received"][1]

    def shipped(key):
        # No queued backorders at the cutoff on these routes. The difference
        # between units shipped and units received is still in transit.
        assert links[key]["backorders"] == [0, 0]
        return links[key]["orders_placed"][1]

    # C1: component factories' finished output balances with their own
    # physical inventories and the quantities dispatched to F3.
    for site in ("F1", "F2"):
        assert 160 + nodes[site]["production"] == (
            nodes[site]["inventory"] + shipped(f"L_{site}_F3"))
    # C1/B consumption at F3 and C2/B consumption at F4; no in-process
    # batches at these two factories at the selected final cutoff.
    assert not nodes["F3"]["production_in_progress"]
    assert not nodes["F4"]["production_in_progress"]
    assert received("L_F1_F3") + received("L_F2_F3") == (
        2 * nodes["F3"]["production"] + nodes["F3"]["raw_inventory"]["C1"])
    assert received("L_S2_F3") == nodes["F3"]["production"] + nodes["F3"]["raw_inventory"]["B"]
    assert received("L_F3_F4") == nodes["F4"]["production"] + nodes["F4"]["raw_inventory"]["C2"]
    assert received("L_S2_F4") == nodes["F4"]["production"] + nodes["F4"]["raw_inventory"]["B"]
    assert 60 + nodes["F3"]["production"] == nodes["F3"]["inventory"] + shipped("L_F3_F4")
    assert 40 + nodes["F4"]["production"] == nodes["F4"]["inventory"] + shipped("L_F4_R1")
    assert shipped("L_F3_F4") - received("L_F3_F4") == 20
    assert shipped("L_F4_R1") - received("L_F4_R1") == 20
    assert 40 + received("L_F4_R1") == nodes["R1"]["inventory"] + 300


def test_reserve_component_factory_used_only_during_failure():
    control = run("control")["scenario_snapshots"]["after"]
    assert control["nodes"]["F2"]["production"] == 0
    assert control["links"]["L_F2_F3"]["orders_placed"] == [0, 0]
    phases = run("component_failure")["scenario_snapshots"]
    before, during, after = (phases[key] for key in ("before", "during", "after"))
    assert during["nodes"]["F1"]["status"] == "inactive"
    assert after["nodes"]["F1"]["status"] == "active"
    assert before["links"]["L_F1_F3"]["orders_placed"] == during["links"]["L_F1_F3"]["orders_placed"]
    assert after["links"]["L_F1_F3"]["orders_placed"][1] > during["links"]["L_F1_F3"]["orders_placed"][1]
    assert before["links"]["L_F2_F3"]["orders_placed"] == [0, 0]
    assert during["links"]["L_F2_F3"]["orders_placed"] == [1, 240]
    assert after["links"]["L_F2_F3"]["orders_placed"] == [1, 240]
    assert after["nodes"]["F2"]["production"] == 480


def test_repeatable_component_failure():
    assert run("component_failure")["scenario_snapshots"] == run("component_failure")["scenario_snapshots"]


def test_invalid_product_cycle():
    definition = config()
    next(item for item in definition["products"] if item["id"] == "C1")["bill_of_materials"]["P1"] = 1
    with pytest.raises(ConfigError, match="Cyclic product"):
        build_network(definition)


def test_material_product_id_collision():
    definition = config()
    definition["materials"][0]["id"] = "C1"
    with pytest.raises(ConfigError, match="IDs must be distinct"):
        build_network(definition)


def test_missing_component_source():
    definition = config()
    definition["links"] = [link for link in definition["links"]
                           if link["id"] not in ("L_F1_F3", "L_F2_F3")]
    with pytest.raises(ConfigError, match="missing raw-material or component suppliers"):
        build_network(definition)
