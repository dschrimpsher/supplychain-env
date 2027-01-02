"""Live information grants are distinct from authority and evaluator data."""
from copy import deepcopy
from pathlib import Path

import pytest

from scsim.config_validation import ConfigError
from scsim.environment import SupplyChainEnv, replay_episode
from scsim.scenario_config import load_scenario

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def case(name="external_factory", actor="planner", scope=None):
    scenario = load_scenario(CONFIGS / "scenarios" / f"{name}.yaml")
    scenario.definition["visibility"] = {"actors": {actor: scope or {}}}
    return scenario


def test_explicit_fields_copies_and_public_static_topology():
    scenario = case(scope={
        "nodes": {"F1": ["inventory", "status"], "A1": ["status"]},
        "links": {"LA2": ["status"]}, "demands": {"D1": ["demand_placed"]},
        "governance_links": ["LA2"],
    })
    original = deepcopy(scenario)
    env = SupplyChainEnv(scenario)
    description = env.describe()
    assert description["visibility_mode"] == "actor_scoped"
    assert len(description["topology"]["nodes"]) == 5
    observation = env.reset()
    assert observation["nodes"] == {"F1": {"inventory": 40, "status": "active"}, "A1": {"status": "active"}}
    assert observation["links"] == {"LA2": {"status": "active"}}
    assert set(observation["demands"]["D1"]) == {"demand_placed"}
    assert observation["sourcing"]["relationships"] == {"LA2": {"state": "unqualified"}}
    assert observation["facilities"] == {}
    assert "customer_service" not in observation
    assert "random_streams" not in observation
    assert observation["available_actions"]["replenish"] == [{"node": "F1", "max_quantity": 60}]
    # Authorization-only actions, no hidden state/physical orderability.
    assert observation["available_actions"]["sourcing"] == [
        {"link": "LA2", "action": "qualify"}, {"link": "LA2", "action": "activate"}]
    observation["nodes"]["F1"]["inventory"] = -1
    description["visibility"]["nodes"].clear()
    assert env.observe()["nodes"]["F1"]["inventory"] == 40
    assert scenario == original


def test_hidden_outage_not_leaked_by_mask_metrics_or_delta():
    scenario = case()
    control = deepcopy(scenario)
    control.definition["disruptions"] = []
    envs = [SupplyChainEnv(s) for s in (scenario, control)]
    states = []
    for env in envs:
        env.reset()
        step = env.step([], 13)
        states.append(step["observation"])
        assert step["delta"] == {}
        assert env.get_metrics()["live"] == {}
    assert states[0] == states[1]
    assert states[0]["nodes"] == {} and states[0]["links"] == {}
    for env in envs:
        r = env.step([{"type": "sourcing", "link": "LA2", "action": "qualify"}], 31)
        outcome = r["actions"][0]["outcome"]
        assert outcome["accepted"]
        assert "physical_available" not in outcome and "orders_placed" not in outcome
        assert "can_take_order" not in env.get_audit()["sourcing_actions"][0]
        assert env.get_metrics()["resilience"] is None
        record = env.episode_record()
        assert record["metrics"]["resilience"] is not None
        assert "physical_available" in record["audit"]["sourcing_actions"][0]
        assert replay_episode(record) == record


def test_unknown_actor_fails_closed_and_global_is_unchanged():
    scoped = SupplyChainEnv(case(scope={"nodes": {"A1": ["status"]}}), actor="unknown")
    assert scoped.reset()["nodes"] == {}
    assert scoped.get_metrics()["live"] == {}
    global_env = SupplyChainEnv(load_scenario(CONFIGS / "scenarios/external_factory.yaml"))
    assert len(global_env.reset()["nodes"]) == 5
    assert "visibility_mode" not in global_env.observe()
    assert "customer_service" in global_env.observe()


def test_customer_service_is_explicit_global_opt_in():
    env = SupplyChainEnv(case(scope={"customer_service": True}))
    assert "customer_service" in env.reset()
    step = env.step([], 44)
    assert step["delta"]["customer_demand_units"] == 220
    assert env.get_metrics()["live"]["customer_demand_units"] == 220
    assert env.get_metrics()["resilience"] is None
    assert env.episode_record()["metrics"]["resilience"]["metrics"]["customer_demand_units"] == 220


def test_no_facility_lane_leak():
    env = SupplyChainEnv(case("multiproduct_control"))
    state = env.reset()
    assert state["num_of_facilities"] > 0
    assert state["facilities"] == {} and state["nodes"] == {}


def test_approval_scope_hides_others_audit_but_evaluator_retains_it():
    env = SupplyChainEnv(case("approval_escalated", "local_planner"), actor="local_planner",
                         run_scripted_actions=True)
    env.reset()
    env.step([], 44)
    state = env.observe()
    assert len(state["sourcing"]["approvals"]["requests"]) == 2
    assert set(state["sourcing"]["approvals"]) == {"requests"}
    assert env.get_audit()["sourcing_actions"] == []
    assert len(env.get_audit()["approval_actions"]) == 6
    assert len(env.episode_record()["audit"]["sourcing_actions"]) == 2
    other = SupplyChainEnv(case("approval_escalated", "other"), actor="other", run_scripted_actions=True)
    other.reset()
    other.step([], 44)
    assert other.observe()["sourcing"]["approvals"]["requests"] == []
    assert other.get_audit()["approval_actions"] == []


def test_delegation_visibility_and_permission_are_independent():
    env = SupplyChainEnv(case("delegation_emergency", "local_planner"), actor="local_planner",
                         run_scripted_actions=True)
    env.reset()
    env.step([], 15)
    assert env.observe()["sourcing"]["relationships"] == {}
    assert len(env.observe()["sourcing"]["delegation"]["instances"]) == 1
    assert {"link": "LA2", "action": "deactivate"} in env.available_actions()["sourcing"]
    env.step([], 29)
    assert env.available_actions()["sourcing"] == []
    assert [a["operation"] for a in env.get_audit()["delegation_actions"]] == ["grant", "expire"]
    other = SupplyChainEnv(case("delegation_emergency", "other"), actor="other", run_scripted_actions=True)
    other.reset()
    other.step([], 44)
    assert other.observe()["sourcing"]["delegation"]["instances"] == []
    assert other.get_audit()["delegation_actions"] == []


@pytest.mark.parametrize("scope", [
    {"nodes": {"missing": ["status"]}}, {"nodes": {"A1": ["unknown"]}},
    {"links": {"LA2": ["status", "status"]}}, {"demands": {"D1": "demand_placed"}},
    {"facilities": {}}, {"governance_links": ["LA1"]}, {"customer_service": 1},
])
def test_invalid_visibility(scope):
    with pytest.raises(ConfigError):
        SupplyChainEnv(case(scope=scope))
