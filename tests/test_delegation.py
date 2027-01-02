"""Temporary sourcing authority must never outlive its grant."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from scsim.config_validation import ConfigError
from scsim.environment import SupplyChainEnv, replay_episode
from scsim.experiment_config import load_experiment, run_experiment, write_results
from scsim.scenario_config import build_scenario, load_scenario

CONFIGS = Path(__file__).resolve().parents[1] / "configs"
GRANT = "emergency_source"


def load(name="delegation_emergency"):
    return load_scenario(CONFIGS / "scenarios" / f"{name}.yaml")


def test_matched_emergency_delegation(tmp_path):
    experiment = load_experiment(CONFIGS / "experiments/emergency_delegation_comparison.yaml")
    cases = [s for _, s in experiment.cases]
    definitions = []
    for s in cases:
        assert s.network == cases[0].network
        d = deepcopy(s.definition)
        d.pop("name")
        d["sourcing"]["delegation"].pop("events")
        definitions.append(d)
    assert definitions[0] == definitions[1] == definitions[2]
    result = run_experiment(experiment)
    assert all(p["matched_disruptions"] for p in result.pairs)
    assert len({r["demand_fingerprint"] for r in result.runs}) == 1
    assert [r["customer_fulfilled_units"] for r in result.runs] == [210, 220, 210]
    assert [r["delegation_granted"] for r in result.runs] == [0, 1, 1]
    assert [r["delegation_expired"] for r in result.runs] == [0, 1, 0]
    assert [r["delegation_revoked"] for r in result.runs] == [0, 0, 1]
    assert [r["resilience_recovery_time"] for r in result.runs] == [4, 2, 4]
    none, emergency, revoked = result.sourcing_audits
    assert none["actions"][0]["reason"] == "not_authorized"
    assert emergency["actions"][0]["authority_source"] == "delegated"
    assert emergency["actions"][1]["authority_source"] == "delegated"
    assert emergency["actions"][1]["delegation_instances"] == [1]
    assert emergency["actions"][-1]["reason"] == "not_authorized"
    assert emergency["final"]["relationships"]["LA2"]["state"] == "active"
    assert revoked["actions"][1]["reason"] == "not_authorized"
    assert [a["operation"] for a in emergency["delegation_audit"]] == ["grant", "expire"]
    assert [a["time"] for a in emergency["delegation_audit"]] == [13, 32]
    assert [a["operation"] for a in revoked["delegation_audit"]] == ["grant", "revoke"]
    out = write_results(result, tmp_path / "out")
    assert [json.loads(line) for line in (out / "sourcing.jsonl").read_text().splitlines()] == result.sourcing_audits


def test_exact_expiry_boundary_and_replay():
    env = SupplyChainEnv(load(), actor="local_planner", run_scripted_actions=True)
    env.reset()
    assert env.available_actions()["sourcing"] == []
    assert env.available_actions()["delegation"] == []
    # Scripted grant occurs at day 13; step end excludes that event.
    env.step([], 13)
    assert env.available_actions()["sourcing"] == []
    env.step([], 2)
    assert {"link": "LA2", "action": "deactivate"} in env.available_actions()["sourcing"]
    env.step([], 17)
    # At the exact expiry boundary (before its event executes), authority is
    # invalid by time, even though the expiry event has not been audited yet.
    assert env.available_actions()["sourcing"] == []
    assert env.observe()["sourcing"]["delegation"]["expired"] == 1
    assert [a["operation"] for a in env.get_audit()["delegation_actions"]] == ["grant"]
    action = {"type": "sourcing", "link": "LA2", "action": "deactivate"}
    result = env.step([action], 12)
    assert result["actions"][0]["reason"] == "not_authorized"
    assert result["observation"]["sourcing"]["relationships"]["LA2"]["state"] == "active"
    assert [a["operation"] for a in env.get_audit()["delegation_actions"]] == ["grant", "expire"]
    record = env.episode_record()
    assert replay_episode(record) == record
    assert env.reset()["sourcing"]["delegation"]["active"] == 0


def test_external_grant_revoke_and_scripts_disabled():
    env = SupplyChainEnv(load(), actor="procurement")
    env.reset()
    assert env.available_actions()["delegation"] == [
        {"grant": GRANT, "operation": "grant", "max_duration": 20}]
    grant = {"type": "delegation", "grant": GRANT, "operation": "grant", "duration": 20}
    assert env.step([grant], 1)["actions"][0]["reason"] == "granted"
    assert env.available_actions()["delegation"] == [{"grant": GRANT, "operation": "revoke"}]
    revoke = {"type": "delegation", "grant": GRANT, "operation": "revoke"}
    assert env.step([revoke], 1)["actions"][0]["reason"] == "revoked"
    env.step([], 42)
    record = env.episode_record()
    assert [a["operation"] for a in record["audit"]["delegation_actions"]] == ["grant", "revoke"]
    assert record["final_observation"]["sourcing"]["delegation"]["revoked"] == 1
    assert record["audit"]["sourcing_actions"] == []
    assert replay_episode(record) == record


def test_overlap_scope_and_renewal():
    case = load("delegation_none")
    definition = case.definition["sourcing"]
    definition["actions"] = []
    definition["delegation"]["grants"].append(dict(
        deepcopy(definition["delegation"]["grants"][0]), id="second", actions=["activate"]))
    network = build_scenario(case)
    controller = network["sourcing_controller"]
    d = controller.delegation
    assert d.apply("local_planner", GRANT, "grant", 10)["reason"] == "not_authorized"
    assert d.apply("procurement", GRANT, "grant", 21)["reason"] == "duration_limit"
    assert d.apply("procurement", "unknown", "grant", 1)["reason"] == "unknown_grant"
    assert d.apply("procurement", GRANT, "grant", 2)["accepted"]
    assert d.apply("procurement", GRANT, "grant", 2)["reason"] == "already_active"
    assert d.apply("procurement", "second", "grant", 4)["accepted"]
    assert controller.apply("local_planner", "LA2", "qualify")["accepted"]
    assert d.apply("local_planner", GRANT, "revoke")["reason"] == "not_authorized"
    network["env"].run(until=2)
    assert controller.effective_actions("local_planner", "LA2") == ["activate"]
    assert controller.apply("local_planner", "LA2", "activate")["delegation_instances"] == [2]
    assert controller.apply("local_planner", "LA1", "activate")["reason"] == "unmanaged_relationship"
    assert d.apply("procurement", GRANT, "grant", 2)["accepted"]
    assert d.apply("procurement", "second", "revoke")["accepted"]
    network["env"].run(until=5)
    assert controller.effective_actions("local_planner", "LA2") == []
    assert controller.apply("local_planner", "LA2", "deactivate")["reason"] == "not_authorized"
    assert controller.apply("procurement", "LA2", "deactivate")["accepted"]
    assert d.snapshot()["expired"] == 2 and d.snapshot()["revoked"] == 1
    assert [a["instance"] for a in d.audit if a["operation"] == "expire"] == [1, 3]


def test_external_actor_cannot_spoof_grantor():
    env = SupplyChainEnv(load("delegation_none"), actor="local_planner")
    env.reset()
    action = {"type": "delegation", "grant": GRANT, "operation": "grant", "duration": 10}
    with pytest.raises(ConfigError):
        env.step([dict(action, actor="procurement")], 1)
    assert env.time == 0
    assert env.step([action], 1)["actions"][0]["reason"] == "not_authorized"
    assert env.observe()["sourcing"]["delegation"]["granted"] == 0


@pytest.mark.parametrize("mutation", ["duplicate", "self", "unknown_grantee", "unknown_link",
                                       "unknown_action", "exceeds_base", "zero_duration", "bad_event",
                                       "late_event", "revoke_duration"])
def test_invalid_delegation_configuration(mutation):
    case = load()
    cfg = case.definition["sourcing"]["delegation"]
    template = cfg["grants"][0]
    if mutation == "duplicate":
        cfg["grants"].append(deepcopy(template))
    elif mutation == "self":
        template["grantee"] = "procurement"
    elif mutation == "unknown_grantee":
        template["grantee"] = "unknown"
    elif mutation == "unknown_link":
        template["link"] = "LA1"
    elif mutation == "unknown_action":
        template["actions"] = ["unknown"]
    elif mutation == "exceeds_base":
        template["grantor"], template["grantee"] = "local_planner", "procurement"
    elif mutation == "zero_duration":
        template["max_duration"] = 0
    elif mutation == "bad_event":
        cfg["events"][0]["operation"] = "unknown"
    elif mutation == "late_event":
        cfg["events"][0]["at"] = 44
    else:
        cfg["events"][0]["operation"] = "revoke"
    with pytest.raises(ConfigError):
        build_scenario(case)


def test_grant_does_not_override_physical_outage_or_other_relationship():
    case = load("delegation_none")
    sourcing = case.definition["sourcing"]
    sourcing["actions"] = []
    sourcing["relationships"]["LA1"] = "qualified"
    case.definition["disruptions"].append(
        {"target_type": "node", "target": "A2", "start": 1, "duration": 10})
    network = build_scenario(case)
    controller = network["sourcing_controller"]
    network["env"].run(until=2)
    assert controller.delegation.apply("procurement", GRANT, "grant", 10)["accepted"]
    assert controller.apply("local_planner", "LA1", "activate")["reason"] == "not_authorized"
    assert controller.apply("local_planner", "LA2", "qualify")["accepted"]
    activation = controller.apply("local_planner", "LA2", "activate")
    assert activation["accepted"] and not activation["physical_available"]
    assert not activation["can_take_order"]
    network["env"].run(until=12)
    assert controller.snapshot()["relationships"]["LA2"]["can_take_order"]
    assert controller.effective_actions("local_planner", "LA2") == []


@pytest.mark.parametrize("duration,status", [(1, "expired"), (2, "active")])
def test_delegation_at_horizon_is_not_artificially_revoked(duration, status):
    case = load("delegation_none")
    cfg = case.definition["sourcing"]["delegation"]
    cfg["events"] = [{"at": 43, "actor": "procurement", "grant": GRANT,
                      "operation": "grant", "duration": duration}]
    env = SupplyChainEnv(case, actor="local_planner", run_scripted_actions=True)
    env.reset()
    env.step([], 44)
    assert env.observe()["sourcing"]["delegation"]["instances"][0]["status"] == status
    assert [a["operation"] for a in env.get_audit()["delegation_actions"]] == ["grant"]
    assert env.available_actions()["sourcing"] == []
