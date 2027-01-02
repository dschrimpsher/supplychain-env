"""Approval routes are independently timed, auditable authorization processes."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from scsim.config_validation import ConfigError
from scsim.environment import SupplyChainEnv, replay_episode
from scsim.experiment_config import load_experiment, run_experiment, write_results
from scsim.scenario_config import build_scenario, load_scenario, run_scenario

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def load(name="approval_escalated"):
    return load_scenario(CONFIGS / "scenarios" / f"{name}.yaml")


def test_workflow_comparison(tmp_path):
    experiment = load_experiment(CONFIGS / "experiments/approval_workflow_comparison.yaml")
    scenarios = [s for _, s in experiment.cases]
    assert all(s.network == scenarios[0].network for s in scenarios)
    stripped = []
    for s in scenarios:
        definition = deepcopy(s.definition)
        definition.pop("name")
        definition["sourcing"].pop("approval_routes")
        stripped.append(definition)
    assert stripped[0] == stripped[1] == stripped[2]
    result = run_experiment(experiment)
    assert len({r["demand_fingerprint"] for r in result.runs}) == 1
    assert all(p["matched_disruptions"] for p in result.pairs)
    assert [r["customer_fulfilled_units"] for r in result.runs] == [210, 220, 180]
    assert [r["approval_mean_resolved_delay"] for r in result.runs] == [15, 1, 1]
    assert [r["approval_escalations"] for r in result.runs] == [2, 0, 0]
    assert [r["approval_approved"] for r in result.runs] == [2, 2, 0]
    assert [r["approval_rejected"] for r in result.runs] == [0, 0, 2]
    assert [r["resilience_recovery_time"] for r in result.runs] == [4, 2, 10]
    output = write_results(result, tmp_path / "output")
    records = [json.loads(row) for row in (output / "sourcing.jsonl").read_text().splitlines()]
    assert records == result.sourcing_audits
    assert [r["event"] for r in records[0]["approval_audit"]] == [
        "submitted", "submitted", "escalated", "escalated", "approved", "approved"]
    assert [r["time"] for r in records[0]["approval_audit"]] == [13, 13, 18, 18, 28, 28]
    assert [r["actor"] for r in records[0]["actions"]] == ["procurement"] * 2
    assert [r["sourcing_sequence"] for r in records[0]["approval_audit"][-2:]] == [1, 2]


def test_external_approval_pending_and_replay():
    env = SupplyChainEnv(load(), actor="local_planner")
    initial = env.reset()
    assert initial["available_actions"]["sourcing"] == []
    assert len(initial["available_actions"]["approval"]) == 2
    env.step([], 13)
    requests = [{"type": "approval", "link": "LA2", "action": action}
                for action in ("qualify", "activate")]
    pending = env.step(requests, 5)
    assert [r["reason"] for r in pending["actions"]] == ["approval_pending"] * 2
    assert pending["observation"]["sourcing"]["approvals"]["pending"] == 2
    assert pending["observation"]["available_actions"]["approval"] == []
    assert pending["observation"]["sourcing"]["relationships"]["LA2"]["state"] == "unqualified"
    assert [a["event"] for a in env.get_audit()["approval_actions"]] == ["submitted"] * 2
    env.step([requests[0]], 10)
    # Exclusive end: day 28 reviews have not executed, but escalation has.
    assert env.observe()["sourcing"]["approvals"]["escalations"] == 2
    assert env.observe()["sourcing"]["approvals"]["pending"] == 2
    assert env.get_audit()["external_actions"][-1]["reason"] == "duplicate_pending_request"
    env.step([], 16)
    record = env.episode_record()
    assert record["final_observation"]["sourcing"]["relationships"]["LA2"]["state"] == "active"
    assert record["final_observation"]["sourcing"]["approvals"]["approved"] == 2
    assert replay_episode(record) == record
    assert env.reset()["sourcing"]["approvals"]["submitted"] == 0


def test_pending_at_exclusive_horizon_is_not_rejection():
    case = load()
    for route in case.definition["sourcing"]["approval_routes"]:
        route["stages"][-1]["delay"] = 26  # 13 + 5 + 26 = 44, excluded
    result = run_scenario(case)
    status = result["sourcing_controller"].approvals.snapshot()
    assert status["pending"] == 2 and status["approved"] == 0
    assert status["mean_resolved_delay"] is None
    assert result["sourcing_audit"] == []
    assert all(r["resolved_at"] is None for r in status["requests"])


def test_approval_execution_rechecks_current_relationship_state():
    case = load("approval_expedited")
    case.definition["sourcing"]["actions"].reverse()
    result = run_scenario(case)
    approval = result["sourcing_controller"].approvals.snapshot()
    assert approval["approved"] == 1 and approval["execution_denied"] == 1
    assert result["sourcing_audit"][0]["reason"] == "invalid_transition"
    assert result["sourcing_controller"].snapshot()["relationships"]["LA2"]["state"] == "qualified"


def test_unrouted_requests_and_direct_authority_are_distinct():
    controller = build_scenario(load())["sourcing_controller"]
    assert controller.request_approval("regional_manager", "LA2", "activate")["reason"] == "no_approval_route"
    assert controller.apply("local_planner", "LA2", "qualify")["reason"] == "not_authorized"
    assert controller.request_approval("local_planner", "LA2", "qualify")["accepted"]
    assert controller.request_approval("local_planner", "LA2", "qualify")["reason"] == "duplicate_pending_request"
    status = controller.approvals.snapshot()
    assert status["request_denied"] == 2 and status["pending"] == 1
    status["requests"][0]["status"] = "tampered"
    assert controller.approvals.snapshot()["pending"] == 1


@pytest.mark.parametrize("mutation", [
    "duplicate", "unknown_requester", "unknown_link", "unknown_action", "missing_stages",
    "negative_delay", "unknown_reviewer", "unauthorized_reviewer", "early_approve",
    "final_escalate", "mode",
])
def test_invalid_routes(mutation):
    case = load()
    sourcing = case.definition["sourcing"]
    routes = sourcing["approval_routes"]
    route = routes[0]
    if mutation == "duplicate":
        routes.append(deepcopy(route))
    elif mutation == "unknown_requester":
        route["requester"] = "ghost"
    elif mutation == "unknown_link":
        route["link"] = "LA1"
    elif mutation == "unknown_action":
        route["action"] = "unknown"
    elif mutation == "missing_stages":
        route["stages"] = []
    elif mutation == "negative_delay":
        route["stages"][0]["delay"] = -1
    elif mutation == "unknown_reviewer":
        route["stages"][0]["reviewer"] = "ghost"
    elif mutation == "unauthorized_reviewer":
        route["stages"][-1]["reviewer"] = "regional_manager"
    elif mutation == "early_approve":
        route["stages"][0]["decision"] = "approve"
    elif mutation == "final_escalate":
        route["stages"][-1]["decision"] = "escalate"
    else:
        sourcing["actions"][0]["mode"] = "magic"
    with pytest.raises(ConfigError):
        build_scenario(case)
