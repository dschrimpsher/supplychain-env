"""Sourcing authorization is a separate state from physical link availability."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from scsim.config_validation import ConfigError
from scsim.experiment_config import load_experiment, run_experiment, write_results
from scsim.network_config import load_config
from scsim.scenario_config import Scenario, build_scenario, load_scenario, run_scenario

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def load(name="sourcing_centralized"):
    return load_scenario(CONFIGS / "scenarios" / f"{name}.yaml")


def request(at, action, link="LA2", actor="procurement"):
    return {"at": at, "actor": actor, "link": link, "action": action}


@pytest.mark.parametrize("state", ["unqualified", "qualified"])
def test_autonomous_factory_cannot_purchase_without_activation(state):
    case = load()
    case.definition["sourcing"]["relationships"]["LA2"] = state
    case.definition["sourcing"]["actions"] = []
    result = run_scenario(case)
    final = result["scenario_snapshots"]["final"]
    assert final["links"]["LA2"]["orders_placed"] == [0, 0]
    assert final["links"]["LA2"]["disruptions"] == 0
    assert final["sourcing"]["relationships"]["LA2"] == {
        "state": state, "physical_available": True, "can_take_order": False}
    assert result["lost_sales"][1] > 0


def test_scripted_authority_contrast():
    central, delegated = [run_scenario(load(name)) for name in
                          ("sourcing_centralized", "sourcing_delegated")]
    assert central["scenario_disruptions"] == delegated["scenario_disruptions"]
    assert central["demand_by_customers"] == delegated["demand_by_customers"] == [44, 220]
    assert central["fulfillment_received_by_customers"] == [42, 210]
    assert delegated["fulfillment_received_by_customers"] == [44, 220]
    assert [row["reason"] for row in central["sourcing_audit"]] == [
        "not_authorized", "not_authorized", "accepted", "accepted"]
    assert [row["reason"] for row in delegated["sourcing_audit"]] == [
        "accepted", "accepted", "invalid_transition", "invalid_transition"]
    assert central["sourcing_audit"][2]["orders_placed"] == [0, 0]
    assert delegated["sourcing_audit"][2]["orders_placed"][1] > 0
    assert central["scenario_snapshots"]["after_request"]["sourcing"]["denied_actions"] == 2


def test_direct_api_state_machine_and_scope():
    case = load()
    case.definition["sourcing"]["actions"] = []
    case.definition["sourcing"]["relationships"]["LA1"] = "active"
    network = build_scenario(case)
    controller = network["sourcing_controller"]
    assert not network["links"]["LA2"].can_take_order()
    assert controller.apply("procurement", "LA2", "activate")["reason"] == "invalid_transition"
    assert controller.apply("intruder", "LA2", "qualify")["reason"] == "not_authorized"
    assert controller.apply("procurement", "LA1", "deactivate")["reason"] == "not_authorized"
    assert controller.apply("procurement", "LB1", "deactivate")["reason"] == "unmanaged_relationship"
    assert controller.apply("procurement", "LA2", "unknown")["reason"] == "unknown_action"
    assert controller.apply("procurement", "LA2", "qualify")["accepted"]
    assert not network["links"]["LA2"].can_take_order()
    assert controller.apply("procurement", "LA2", "activate")["accepted"]
    assert network["links"]["LA2"].can_take_order()
    assert controller.apply("procurement", "LA2", "disqualify")["reason"] == "invalid_transition"
    assert controller.apply("procurement", "LA2", "deactivate")["accepted"]
    assert controller.apply("procurement", "LA2", "disqualify")["accepted"]
    assert not network["links"]["LA2"].can_take_order()
    copy = controller.audit
    copy[0]["reason"] = "tampered"
    assert controller.audit[0]["reason"] == "invalid_transition"


@pytest.mark.parametrize("deactivate", [False, True])
def test_physical_recovery_does_not_override_authority(deactivate):
    case = load()
    case.definition["disruptions"].append(
        {"target_type": "link", "target": "LA2", "start": 10, "duration": 10})
    case.definition["checkpoints"] = {"outage": 14, "recovered": 21, "final": 44}
    case.definition["sourcing"]["actions"] = [request(13, "qualify"), request(13, "activate")]
    if deactivate:
        case.definition["sourcing"]["actions"].append(request(16, "deactivate"))
    result = run_scenario(case)
    snapshots = result["scenario_snapshots"]
    assert snapshots["outage"]["sourcing"]["relationships"]["LA2"] == {
        "state": "active", "physical_available": False, "can_take_order": False}
    after = snapshots["recovered"]["sourcing"]["relationships"]["LA2"]
    assert after["physical_available"] is True
    assert after["can_take_order"] is (not deactivate)
    assert bool(snapshots["final"]["links"]["LA2"]["orders_placed"][1]) is (not deactivate)


def test_deactivation_preserves_accepted_inventory_shipment():
    case = Scenario({
        "schema_version": 1, "name": "inventory_gate", "network": "../basic_inventory.yaml",
        "simulation": {"duration": 20},
        "checkpoints": {"before": 1, "received": 3, "final": 20},
        "sourcing": {"relationships": {"L1": "active"},
                     "authorities": {"procurement": {"L1": ["deactivate"]}},
                     "actions": [request(1, "deactivate", link="L1")]},
    }, load_config(CONFIGS / "basic_inventory.yaml"))
    result = run_scenario(case)
    snapshots = result["scenario_snapshots"]
    assert snapshots["before"]["links"]["L1"]["orders_placed"] == [1, 100]
    assert snapshots["before"]["links"]["L1"]["fulfillment_received"] == [0, 0]
    assert snapshots["received"]["links"]["L1"]["fulfillment_received"] == [1, 100]
    assert snapshots["final"]["links"]["L1"]["orders_placed"] == [1, 100]
    assert snapshots["final"]["links"]["L1"]["status"] == "active"
    assert snapshots["final"]["sourcing"]["relationships"]["L1"]["can_take_order"] is False


def test_time_zero_activation_order_and_repeatability():
    case = load()
    case.definition["sourcing"]["actions"] = [
        request(0, "qualify"), request(0, "activate"), request(10, "deactivate")]
    original = deepcopy(case)
    first = run_scenario(case)
    again = run_scenario(case)
    assert first["sourcing_audit"] == again["sourcing_audit"]
    assert first["scenario_snapshots"] == again["scenario_snapshots"]
    assert case == original
    assert first["sourcing_audit"][0]["time"] == 0
    assert first["sourcing_audit"][1]["accepted"] is True


@pytest.mark.parametrize("change", [
    {"relationships": {"missing": "active"}},
    {"relationships": {"LA2": "inactive"}},
    {"authorities": {"planner": {"LA1": ["activate"]}}},
    {"authorities": {"planner": {"LA2": ["unknown"]}}},
    {"actions": [request(44, "activate")]},
    {"actions": [request(-1, "qualify")]},
    {"actions": [request(1, "unknown")]},
])
def test_invalid_configuration(change):
    case = load()
    case.definition["sourcing"].update(change)
    with pytest.raises(ConfigError):
        build_scenario(case)


def test_paired_export(tmp_path):
    experiment = load_experiment(CONFIGS / "experiments/sourcing_authority_paired.yaml")
    result = run_experiment(experiment)
    assert result.pairs[0]["matched_disruptions"]
    assert result.pairs[0]["customer_fulfilled_units"] == 10
    assert result.runs[0]["sourcing_accepted_actions"] == 2
    assert result.runs[1]["sourcing_denied_actions"] == 2
    assert next(row for row in result.paired_summary if
                row["metric"] == "customer_fulfilled_units")["ci95_low"] is None
    out = write_results(result, tmp_path / "output")
    records = [json.loads(line) for line in (out / "sourcing.jsonl").read_text().splitlines()]
    assert records == result.sourcing_audits
    assert records[0]["actions"][0]["reason"] == "not_authorized"


def test_same_supplier_separate_buyer_relationships():
    case = load("reference_control")
    case.definition["sourcing"] = {
        "relationships": {"L_A1_F1": "unqualified", "L_A1_F3": "active"},
        "authorities": {},
    }
    result = run_scenario(case)
    last = max(result["scenario_snapshots"].values(), key=lambda snap: snap["time"])
    assert last["links"]["L_A1_F1"]["orders_placed"] == [0, 0]
    assert last["links"]["L_A1_F3"]["orders_placed"][1] > 0
    assert last["links"]["L_A2_F1"]["orders_placed"][1] > 0
    assert last["sourcing"]["relationships"]["L_A1_F1"]["physical_available"] is True
