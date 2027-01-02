"""Verify the controlled governance comparison and its authorization mechanism."""
from copy import deepcopy
import json
from pathlib import Path

from scsim.experiment_config import load_experiment, run_experiment, write_results
from scsim.scenario_config import run_scenario

EXPERIMENT = Path(__file__).resolve().parents[1] / (
    "configs/experiments/governance_authority_comparison.yaml")


def test_only_local_authority_varies():
    experiment = load_experiment(EXPERIMENT)
    scenarios = [scenario for _, scenario in experiment.cases]
    assert [s.definition["name"] for s in scenarios] == [
        "sourcing_centralized", "sourcing_restricted", "sourcing_delegated"]
    assert all(s.network == scenarios[0].network for s in scenarios)
    normalized = []
    for scenario in scenarios:
        definition = deepcopy(scenario.definition)
        definition.pop("name")
        definition["sourcing"]["authorities"].pop("local_planner")
        normalized.append(definition)
    assert normalized[0] == normalized[1] == normalized[2]
    assert [s.definition["sourcing"]["authorities"]["local_planner"]
            for s in scenarios] == [
        {}, {"LA2": ["activate"]}, {"LA2": ["qualify", "activate"]}]


def test_governance_comparison_results_and_export(tmp_path):
    result = run_experiment(load_experiment(EXPERIMENT))
    assert len({row["demand_fingerprint"] for row in result.runs}) == 1
    assert all(row["matched_disruptions"] for row in result.pairs)
    assert len({row["disruption_fingerprint"] for row in result.runs}) == 1
    assert [row["customer_demand_units"] for row in result.runs] == [220] * 3
    assert [row["customer_unfulfilled_units"] for row in result.runs] == [10, 10, 0]
    assert [row["resilience_below_target_time"] for row in result.runs] == [2, 2, 0]
    assert [row["resilience_recovery_time"] for row in result.runs] == [4, 4, 2]
    assert [row["resilience_transport_order_cost"] for row in result.runs] == [150, 150, 225]
    assert all(row["resilience_recovery_confirmed"] == 1 for row in result.runs)
    audits = [record["actions"] for record in result.sourcing_audits]
    assert [[a["reason"] for a in audit] for audit in audits] == [
        ["not_authorized", "not_authorized", "accepted", "accepted"],
        ["not_authorized", "invalid_transition", "accepted", "accepted"],
        ["accepted", "accepted", "invalid_transition", "invalid_transition"],
    ]
    assert [next(a["time"] for a in audit if a["accepted"] and a["action"] == "activate")
            for audit in audits] == [28, 28, 13]
    assert [row["sourcing_denied_actions"] for row in result.runs] == [2, 2, 2]
    assert [row["customer_fulfilled_units"] for row in result.pairs] == [0, 10]
    assert all(row["ci95_low"] is None for row in result.paired_summary)
    output = write_results(result, tmp_path / "comparison")
    assert [json.loads(line) for line in (output / "sourcing.jsonl").read_text().splitlines()] == result.sourcing_audits


def test_restricted_activation_works_when_reserve_already_qualified():
    restricted = deepcopy(load_experiment(EXPERIMENT).cases[1][1])
    restricted.definition["sourcing"]["relationships"]["LA2"] = "qualified"
    result = run_scenario(restricted)
    actions = result["sourcing_audit"]
    assert actions[0]["reason"] == "not_authorized"
    assert actions[1]["accepted"] is True
    assert actions[1]["time"] == 13
    assert actions[1]["after"] == "active"
    assert result["fulfillment_received_by_customers"] == [44, 220]
