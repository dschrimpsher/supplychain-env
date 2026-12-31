"""External decision boundaries, scoped controls, paired runs and replay."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from scsim.config_validation import ConfigError
from scsim.environment import SupplyChainEnv, replay_episode, run_policy
from scsim.experiment_config import load_experiment, run_experiment, write_results
from scsim.experiments.external_policy import policy_factory
from scsim.scenario_config import load_scenario, run_scenario

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def load(name="external_inventory"):
    return load_scenario(CONFIGS / "scenarios" / f"{name}.yaml")


def env(name="external_inventory", **kwargs):
    return SupplyChainEnv(load(name), **kwargs)


def order(quantity=100, node="R1"):
    return {"type": "replenish", "node": node, "quantity": quantity}


def source(action, link="LA2"):
    return {"type": "sourcing", "action": action, "link": link}


def test_reset_and_observation_are_copies_without_future_information():
    case = load("external_factory")
    original = deepcopy(case)
    control = SupplyChainEnv(case)
    with pytest.raises(RuntimeError, match="reset"):
        control.observe()
    state = control.reset(42)
    assert state["time"] == 0 and not state["done"]
    assert state["nodes"]["F1"]["replenishment_mode"] == "external"
    assert state["links"]["LA2"]["can_take_order"] is False
    assert state["available_actions"]["sourcing"] == [{"link": "LA2", "action": "qualify"}]
    assert "random_streams" not in state and "scenario_disruptions" not in state
    description = control.describe()
    assert "simulation" not in description["topology"] and "disruptions" not in description
    assert control.get_metrics()["resilience"] is None
    with pytest.raises(RuntimeError, match="completion"):
        control.episode_record()
    json.dumps(state, allow_nan=False)
    json.dumps(description, allow_nan=False)
    state["nodes"]["F1"]["inventory"] = -100
    description["manual_nodes"].clear()
    assert control.observe()["nodes"]["F1"]["inventory"] == 40
    assert control.describe()["manual_nodes"] == ["F1"]
    assert case == original


def test_manual_inventory_without_actions_never_orders():
    control = env()
    control.reset()
    outcome = control.step([], 20)
    assert outcome["done"]
    assert outcome["observation"]["links"]["L1"]["orders_placed"] == [0, 0]
    assert control.get_metrics()["live"]["customer_fulfilled_units"] == 50
    assert control.get_metrics()["resilience"]["metrics"]["customer_fill_rate_pct"] == 25


def test_manual_order_flows_through_native_inventory_and_delta():
    control = env()
    control.reset()
    first = control.step([order()], 3)
    assert first["actions"][0]["reason"] == "submitted"
    assert first["observation"]["links"]["L1"]["orders_placed"] == [1, 100]
    assert first["observation"]["links"]["L1"]["fulfillment_received"] == [1, 100]
    assert first["delta"]["customer_demand_units"] == 30
    last = control.step([], 50)
    assert last["end"] == 20 and last["elapsed"] == 17 and last["done"]
    assert first["delta"]["customer_demand_units"] + last["delta"]["customer_demand_units"] == 200
    assert control.get_metrics()["live"]["customer_fulfilled_units"] == 150
    assert control.get_metrics()["resilience"]["metrics"]["resilience_transport_order_cost"] == 5
    assert last["observation"]["links"]["L1"]["orders_placed"] == [1, 100]
    with pytest.raises(RuntimeError, match="complete"):
        control.step([], 1)


def test_actor_quantity_capacity_and_native_mode_denials():
    control = env(actor="intruder")
    control.reset()
    assert control.available_actions()["replenish"] == []
    assert control.step([order()], 1)["actions"][0]["reason"] == "not_authorized"
    control = env()
    control.reset()
    assert control.step([order(101)], 1)["actions"][0]["reason"] == "authority_quantity_limit"
    assert control.step([order(50, "S1")], 1)["actions"][0]["reason"] == "not_manually_controlled"
    case = load()
    case.definition["operations"]["authorities"]["planner"]["R1"]["max_quantity"] = 200
    control = SupplyChainEnv(case)
    control.reset()
    assert control.step([order(101)], 1)["actions"][0]["reason"] == "capacity_limit"
    assert control.observe()["links"]["L1"]["orders_placed"] == [0, 0]


@pytest.mark.parametrize("actions,duration", [
    ([{**order(), "actor": "procurement"}], 1),
    ([order(), order()], 1),
    ([order(), source("qualify")], 1),
    ([order(-1)], 1),
    ([order(), {"type": "unknown"}], 1),
    ([], 0), ([], True), ([], float("inf")), (None, 1),
])
def test_malformed_batches_do_not_advance_or_partially_apply(actions, duration):
    control = env()
    before = control.reset()
    with pytest.raises(ConfigError):
        control.step(actions, duration)
    assert control.observe() == before
    assert control.get_audit()["external_actions"] == []


def test_factory_same_episode_failover_and_bom():
    control = env("external_factory")
    control.reset()
    first = control.step([order(20, "F1")], 12)
    # Numeric SimPy cutoffs exclude events at the target timestamp.
    assert first["observation"]["nodes"]["A1"]["status"] == "active"
    second = control.step([], 1)
    assert second["observation"]["nodes"]["A1"]["status"] == "inactive"
    assert control.step([order(10, "F1")], 1)["actions"][0]["reason"] == "no_eligible_supplier"
    actions = [source("qualify"), source("activate"), order(30, "F1")]
    r = control.step(actions, 5)
    assert all(a["accepted"] for a in r["actions"])
    assert r["observation"]["links"]["LA2"]["orders_placed"] == [1, 60]
    assert r["observation"]["links"]["LB1"]["orders_placed"] == [2, 50]
    assert r["observation"]["links"]["LA1"]["orders_placed"] == [1, 40]
    control.step([], 100)
    assert control.done and control.episode_record()["audit"]["external_actions"][-1]["accepted"]


def test_disrupted_manual_site_rejects_request():
    case = load()
    case.definition["disruptions"] = [{"target_type": "node", "target": "R1", "start": 1, "duration": 3}]
    control = SupplyChainEnv(case)
    control.reset()
    control.step([], 2)
    assert control.step([order()], 1)["actions"][0]["reason"] == "site_disrupted"


def test_scripted_sourcing_disabled_by_default_and_explicit_replay_opt_in():
    case = load("sourcing_centralized")
    control = SupplyChainEnv(case, actor="local_planner")
    control.reset()
    control.step([], 14)
    denied = control.step([source("qualify")], 1)
    assert denied["actions"][0]["reason"] == "not_authorized"
    control.step([], 100)
    assert len(control.get_audit()["sourcing_actions"]) == 1
    assert control.observe()["links"]["LA2"]["orders_placed"] == [0, 0]

    enabled = SupplyChainEnv(case, run_scripted_actions=True)
    enabled.reset()
    enabled.step([], 100)
    batch = run_scenario(case)
    assert enabled.get_metrics()["resilience"] == batch["resilience"]
    assert enabled.get_audit()["sourcing_actions"] == batch["sourcing_audit"]


def test_stochastic_step_replay_and_reset():
    case = load("stochastic_recurring_disruptions")
    control = SupplyChainEnv(case)
    result = []
    for seed in (42, 42, 43):
        control.reset(seed)
        while not control.done:
            control.step([], 7)
        result.append(control.episode_record())
    assert result[0] == result[1]
    assert result[0]["realized_disruptions"] != result[2]["realized_disruptions"]
    assert result[0]["metrics"]["resilience"] == run_scenario(case)["resilience"]
    assert replay_episode(json.loads(json.dumps(result[0], allow_nan=False))) == result[0]
    corrupted = deepcopy(result[0])
    corrupted["metrics"]["live"]["customer_fulfilled_units"] = -1
    with pytest.raises(ConfigError, match="replay mismatch"):
        replay_episode(corrupted)


@pytest.mark.parametrize("operations", [
    {"manual_nodes": ["S1"], "authorities": {}},
    {"manual_nodes": ["R1", "R1"], "authorities": {}},
    {"manual_nodes": [], "authorities": {"planner": {"R1": {"max_quantity": 20}}}},
    {"manual_nodes": ["R1"], "authorities": {"planner": {"R1": {"max_quantity": 0}}}},
])
def test_bad_operations_config(operations):
    case = load()
    case.definition["operations"] = operations
    with pytest.raises(ConfigError):
        SupplyChainEnv(case).reset()


def test_policy_and_paired_episode_export(tmp_path):
    experiment = load_experiment(CONFIGS / "experiments/external_policy_paired.yaml")
    seen = []

    def factory(description):
        assert "seed" not in description and "disruptions" not in description
        seen.append(description["scenario"])
        return policy_factory(description)

    result = run_experiment(experiment, policy_factory=factory, decision_interval=1,
                            policy_id="demo_order_up_to_v1")
    assert seen == ["resilience_retail_control", "external_inventory"]
    assert len(result.episodes) == 2 and result.pairs[0]["matched_disruptions"]
    assert result.runs[0]["external_accepted_actions"] == 0
    assert result.runs[1]["external_accepted_actions"] > 0
    out = write_results(result, tmp_path / "results")
    entries = [json.loads(line) for line in (out / "episodes.jsonl").read_text().splitlines()]
    assert entries == result.episodes
    assert replay_episode(entries[1]) == entries[1]
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["execution"]["policy_id"] == "demo_order_up_to_v1"
    assert manifest["execution"]["decision_interval"] == 1


def test_run_policy_returns_complete_record():
    record = run_policy(load(), lambda obs: [], decision_interval=6, seed=5)
    assert record["seed"] == 5 and record["metrics"]["complete"]
    assert record["decision_batches"][-1]["end"] == 20


def test_no_reward_or_observation_of_future_episode():
    control = env("stochastic_control")
    control.reset()
    r = control.step([], 2)
    assert "reward" not in r
    assert control.get_metrics()["resilience"] is None
    assert "random_streams" not in r["observation"]


def test_invalid_seed_and_unknown_action_are_distinct():
    control = env("external_factory")
    with pytest.raises(ConfigError):
        control.reset(True)
    control.reset()
    assert control.step([source("not-an-action")], 1)["actions"][0]["reason"] == "unknown_action"
    assert control.time == 1
