"""SKU-specific storage, physical facility mapping and selective disruptions."""
from copy import deepcopy
from pathlib import Path

import pytest

from scsim.network_config import ConfigError, build_network, load_config, run_config
from scsim.scenario_config import build_scenario, load_scenario, run_scenario


CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def config():
    return load_config(CONFIGS / "multiproduct_warehouses.yaml")


def load(name):
    return load_scenario(CONFIGS / "scenarios" / f"multiproduct_{name}.yaml")


def run(name):
    return run_scenario(load(name))


def units(snapshot, link):
    return snapshot["links"][link]["orders_placed"][1]


def test_physical_facilities_and_sku_lanes_are_distinct():
    data = config()
    original = deepcopy(data)
    network = build_network(data)
    assert network["num_of_nodes"] == 10
    assert network["num_of_facilities"] == 8
    assert network["num_of_links"] == 11
    assert network["facilities"]["W1"]["members"] == {"C1": "W1_C1", "C2": "W1_C2"}
    c1, c2 = (network["nodes"][key] for key in ("W1_C1", "W1_C2"))
    assert c1.inventory is not c2.inventory
    assert c1.inventory.capacity == 200 and c2.inventory.capacity == 120
    assert c1.raw_material.ID == "C1" and c2.raw_material.ID == "C2"
    assert c1.raw_material is network["nodes"]["F1"].raw_material
    assert data == original


@pytest.mark.parametrize("name", ["control", "facility_failure", "sku_failure"])
def test_component_inventory_balances_and_customer_service(name):
    result = run(name)
    final = result["scenario_snapshots"]["after"]
    assert final["num_of_facilities"] == 8
    assert result["fulfillment_received_by_customers"] == [60, 300]
    assert result["lost_sales"] == [0, 0]
    assert final["nodes"]["F3"]["production"] == 300
    assert not final["nodes"]["F3"]["production_in_progress"]
    for sku, factory, initial, required in (("C1", "F1", 100, 2), ("C2", "F2", 60, 1)):
        received_at_assembly = 0
        for warehouse in ("W1", "W2"):
            lane_id = f"{warehouse}_{sku}"
            lane = final["facilities"][warehouse]["inventory_by_sku"][sku]
            assert lane == final["nodes"][lane_id]
            inbound = final["links"][f"L_{factory}_{warehouse}"]
            outbound = final["links"][f"L_{warehouse}_{sku}_F3"]
            # No queued outbound orders or dropped units at this cutoff.
            assert outbound["backorders"] == [0, 0]
            assert lane["dropped_units"] == 0
            assert initial + inbound["fulfillment_received"][1] == (
                lane["inventory"] + outbound["orders_placed"][1])
            assert lane["inbound_outstanding_units"] == (
                inbound["orders_placed"][1] - inbound["fulfillment_received"][1])
            assert lane["inbound_in_transit_units"] == (
                lane["inbound_outstanding_units"] - inbound["backorders"][1])
            received_at_assembly += outbound["fulfillment_received"][1]
        assert received_at_assembly == required * final["nodes"]["F3"]["production"] + (
            final["nodes"]["F3"]["raw_inventory"][sku])
    assert final["nodes"]["R1"]["inventory"] == 20


def test_control_has_different_sku_pipeline_quantities():
    final = run("control")["scenario_snapshots"]["after"]
    lanes = final["facilities"]["W1"]["inventory_by_sku"]
    assert lanes["C1"]["inventory"] == 80
    assert lanes["C1"]["inbound_in_transit_units"] == 120
    assert lanes["C2"]["inventory"] == 60
    assert lanes["C2"]["inbound_in_transit_units"] == 0
    assert units(final, "L_W2_C1_F3") == units(final, "L_W2_C2_F3") == 0


@pytest.mark.parametrize(("case", "status", "backup_c1", "backup_c2"), [
    ("facility_failure", "inactive", 200, 100),
    ("sku_failure", "partial", 200, 0),
])
def test_facility_or_sku_disruption(case, status, backup_c1, backup_c2):
    phases = run(case)["scenario_snapshots"]
    before, during, after = (phases[k] for k in ("before", "during", "after"))
    assert before["facilities"]["W1"]["status"] == "active"
    assert during["facilities"]["W1"]["status"] == status
    assert after["facilities"]["W1"]["status"] == "active"
    for sku, expected in (("C1", backup_c1), ("C2", backup_c2)):
        alternate = f"L_W2_{sku}_F3"
        primary = f"L_W1_{sku}_F3"
        assert units(before, alternate) == 0
        assert units(during, alternate) == units(after, alternate) == expected
        if expected > 0:
            assert units(during, primary) == units(before, primary)
            assert units(after, primary) > units(during, primary)
        else:
            assert units(during, primary) > units(before, primary)


def test_overlapping_group_and_lane_disruption_rejected():
    scenario = load("facility_failure")
    scenario.definition["disruptions"].append(
        {"target_type": "node", "target": "W1_C1", "start": 20, "duration": 2})
    with pytest.raises(ConfigError, match="overlapping or touching"):
        build_scenario(scenario)


@pytest.mark.parametrize(("action", "message"), [
    ("wrong_sku", "SKU mismatch"),
    ("unknown_sku", "unknown SKU"),
    ("duplicate_member", "duplicate facility membership"),
    ("duplicate_sku", "duplicate SKU"),
    ("unknown_member", "unknown facility member"),
    ("untyped_member", "typed inventory lanes"),
    ("facility_collision", "duplicate facility id"),
])
def test_invalid_facility_config(action, message):
    data = config()
    if action == "wrong_sku":
        next(x for x in data["links"] if x["id"] == "L_F1_W1")["source"] = "F2"
    elif action == "unknown_sku":
        next(x for x in data["nodes"] if x["id"] == "W1_C1")["sku"] = "unknown"
    elif action == "duplicate_member":
        data["facilities"][1]["members"][0] = "W1_C1"
    elif action == "duplicate_sku":
        next(x for x in data["nodes"] if x["id"] == "W1_C2")["sku"] = "C1"
    elif action == "unknown_member":
        data["facilities"][0]["members"][0] = "missing"
    elif action == "untyped_member":
        next(x for x in data["nodes"] if x["id"] == "W1_C1").pop("sku")
    elif action == "facility_collision":
        data["facilities"][0]["id"] = "F1"
    with pytest.raises(ConfigError, match=message):
        build_network(data)


def test_repeatable_facility_outage():
    assert run("facility_failure")["scenario_snapshots"] == run("facility_failure")["scenario_snapshots"]


def test_two_sku_retail_facility_with_distinct_demands():
    data = config()
    # Use the same component outputs as separate retail products, no assembly.
    data["nodes"] = [x for x in data["nodes"] if x["id"] not in ("F3", "R1")]
    data["links"] = [x for x in data["links"] if x["source"] != "F3" and x["sink"] != "F3"]
    for sku, quantity in (("C1", 4), ("C2", 7)):
        ident = f"R_{sku}"
        data["nodes"].append({"id": ident, "name": ident, "node_type": "retailer",
                              "sku": sku, "capacity": 40, "initial_level": 40,
                              "inventory_holding_cost": 0.2,
                              "replenishment": {"type": "ss", "s": 20, "S": 40},
                              "product_buy_price": 12, "product_sell_price": 15})
        data["links"].append({"id": f"L_{sku}_R", "source": f"W1_{sku}", "sink": ident,
                              "cost": 2, "lead_time": 1})
    data["facilities"].append({"id": "R", "name": "Retail store", "members": ["R_C1", "R_C2"]})
    data["demands"] = [
        {"id": f"D_{sku}", "name": sku, "demand_node": f"R_{sku}",
         "order_interval": 1, "order_quantity": qty}
        for sku, qty in (("C1", 4), ("C2", 7))
    ]
    network = run_config(data)
    assert network["facilities"]["R"]["members"] == {"C1": "R_C1", "C2": "R_C2"}
    assert network["demand_by_customers"] == [120, 660]
    assert network["fulfillment_received_by_customers"] == [120, 660]
    for sku, qty in (("C1", 240), ("C2", 420)):
        assert network["demands"][f"D_{sku}"].stats.fulfillment_received == [60, qty]
