"""Scenario adapter tests against the independent Python disruption controls."""
from copy import deepcopy
from pathlib import Path

import pytest

from scsim.experiments.disruptions import SCENARIOS, run_sim
from scsim.network_config import ConfigError, SUMMARY_KEYS, load_config
from scsim.scenario_config import Scenario, build_scenario, load_scenario, run_scenario


CONFIGS = Path(__file__).resolve().parents[1] / "configs"
SCENARIO_DIR = CONFIGS / "scenarios"


def load(name="both_suppliers"):
    return load_scenario(SCENARIO_DIR / f"{name}.yaml")


@pytest.mark.parametrize("name", SCENARIOS)
def test_equivalent_to_characterized_experiment(name):
    result = run_scenario(load(name))
    baseline = run_sim(name)
    for key in (*SUMMARY_KEYS, "transportation_cost", "demand_by_site",
                "fulfillment_received_by_site", "inventory_waste", "shortage"):
        assert result[key] == baseline[key], key
    for phase, original in baseline["phase_snapshots"].items():
        actual = result["scenario_snapshots"][phase]
        assert actual["time"] == original["time"]
        assert actual["summary"]["demand_by_customers"] == original["customer_demand"]
        assert actual["summary"]["fulfillment_received_by_customers"] == original["customer_fulfillment"]
        assert actual["summary"]["lost_sales"] == original["lost_sales"]
        assert actual["nodes"]["F1"]["production"] == original["production"]
        assert actual["nodes"]["F1"]["blocked"] == original["factory_blocked"]
        assert actual["nodes"]["F1"]["inventory"] == original["factory_inventory"]
        assert actual["nodes"]["R1"]["inventory"] == original["retailer_inventory"]
        for site, counts in original["supplier_orders"].items():
            assert actual["nodes"][site]["orders_received"] == counts
        for site, status in original["node_status"].items():
            assert actual["nodes"][site]["status"] == status
        assert actual["links"]["LA1"]["status"] == original["link_status"]


@pytest.mark.parametrize(("kind", "target"), [("node", "A1"), ("link", "LA1")])
def test_absolute_windows_do_not_repeat(kind, target):
    scenario = load("control")
    scenario.definition["simulation"]["duration"] = 60
    scenario.definition["disruptions"] = [
        {"target_type": kind, "target": target, "start": 4, "duration": 3},
        {"target_type": kind, "target": target, "start": 13, "duration": 5},
    ]
    scenario.definition["checkpoints"] = {
        "before": 4, "first": 5, "gap": 8, "second": 14, "recovered": 19,
    }
    result = run_scenario(scenario)
    snapshots = result["scenario_snapshots"]
    assert [snapshots[k][kind + "s"][target]["status"] for k in
            ("before", "first", "gap", "second", "recovered", "final")] == [
                "active", "inactive", "active", "inactive", "active", "active",
            ]
    assert snapshots["final"][kind + "s"][target]["disruptions"] == 2
    assert snapshots["final"][kind + "s"][target]["disrupted_time"] == 8
    assert snapshots["first"][kind + "s"][target]["disruptions"] == 1


def test_fresh_networks_and_repeatability():
    scenario = load()
    original = deepcopy(scenario)
    first = run_scenario(scenario)
    second = run_scenario(scenario)
    assert first["env"] is not second["env"]
    assert first["scenario_snapshots"] == second["scenario_snapshots"]
    assert scenario == original
    assert first["scenario_seed"] == 42
    assert scenario.network["simulation"]["duration"] == 20


def test_scenario_on_basic_network():
    scenario = load("control")
    scenario.definition["network"] = "../basic_inventory.yaml"
    scenario.definition["simulation"]["duration"] = 20
    scenario.definition.pop("checkpoints")
    basic = Scenario(scenario.definition, load_config(CONFIGS / "basic_inventory.yaml"))
    result = run_scenario(basic)
    assert result["fulfillment_received_by_customers"] == [20, 200]
    assert list(result["scenario_snapshots"]) == ["final"]


@pytest.mark.parametrize(("key", "value", "message"), [
    ("target", "missing", "unknown node target"),
    ("target_type", "factory", "expected node or link"),
    ("start", 0, "invalid numeric"),
    ("start", 44, "within the simulation horizon"),
    ("duration", 0, "invalid numeric"),
    ("duration", 50, "within the simulation horizon"),
    ("impact", "destroy", "unknown"),
])
def test_bad_disruptions(key, value, message):
    scenario = load("supplier_failure")
    scenario.definition["disruptions"][0][key] = value
    with pytest.raises(ConfigError, match=message):
        build_scenario(scenario)


@pytest.mark.parametrize("start", [15, 32])
def test_overlapping_or_touching_windows(start):
    scenario = load("supplier_failure")
    scenario.definition["disruptions"].append(
        {"target_type": "node", "target": "A1", "start": start, "duration": 2})
    with pytest.raises(ConfigError, match="overlapping or touching"):
        build_scenario(scenario)


@pytest.mark.parametrize("checkpoints", [{"bad": 45}, {"a": 12, "b": 12}, {"final": 12}])
def test_invalid_checkpoints(checkpoints):
    scenario = load("control")
    scenario.definition["checkpoints"] = checkpoints
    with pytest.raises(ConfigError, match="invalid or duplicate time"):
        build_scenario(scenario)


def test_unsupported_seed():
    scenario = load("control")
    scenario.definition["simulation"]["seed"] = -1
    with pytest.raises(ConfigError, match="nonnegative integer"):
        build_scenario(scenario)


def test_duplicate_yaml_key(tmp_path):
    path = tmp_path / "scenario.yaml"
    path.write_text("network: first.yaml\nnetwork: second.yaml\n")
    with pytest.raises(ConfigError, match="duplicate YAML key"):
        load_scenario(path)
