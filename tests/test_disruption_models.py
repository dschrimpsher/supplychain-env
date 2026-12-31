"""Exogenous recurrent disruption generation, execution and replay."""
from copy import deepcopy
from pathlib import Path
import json

import pytest

from scsim.config_validation import ConfigError
from scsim.experiment_config import Experiment, load_experiment, run_experiment, write_results
from scsim.scenario_config import (
    load_scenario, materialize_scenario, realize_disruptions, run_scenario,
)

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def scenario(name="stochastic_recurring_disruptions"):
    return load_scenario(CONFIGS / "scenarios" / f"{name}.yaml")


def model(name="fixed", targets=None, uptime=4, duration=3):
    return {"id": name, "targets": targets or [{"target_type": "node", "target": "B1"}],
            "uptime": uptime, "duration": duration}


def test_recurrent_schedule_and_end_clipping():
    case = scenario("stochastic_control")
    case.definition["simulation"]["duration"] = 13
    case.definition["checkpoints"] = {"first": 5, "recovered": 8, "second": 12}
    case.definition["disruption_models"] = [model()]
    realized = realize_disruptions(case)
    assert [(w["start"], w["duration"]) for w in realized["windows"]] == [(4, 3), (11, 2)]
    assert realized["episodes"][-1]["sampled_duration"] == 3
    run = run_scenario(case)
    snapshots = run["scenario_snapshots"]
    assert [snapshots[k]["nodes"]["B1"]["status"] for k in
            ("first", "recovered", "second", "final")] == ["inactive", "active", "inactive", "inactive"]
    assert snapshots["final"]["nodes"]["B1"]["disruptions"] == 2


def test_replay_and_independent_streams():
    case = scenario()
    original = deepcopy(case)
    first = run_scenario(case)
    repeat = run_scenario(case)
    replay = run_scenario(materialize_scenario(case))
    assert first["scenario_disruptions"] == repeat["scenario_disruptions"]
    assert first["scenario_disruptions"]["windows"] == replay["scenario_disruptions"]["windows"]
    assert first["scenario_snapshots"] == repeat["scenario_snapshots"] == replay["scenario_snapshots"]
    assert case == original
    baseline = run_scenario(scenario("stochastic_control"))
    for key, snap in first["scenario_snapshots"].items():
        assert snap["random_streams"]["demand"]
    final = first["scenario_snapshots"]["final"]
    control_final = baseline["scenario_snapshots"]["after"]
    assert final["random_streams"]["demand"] == control_final["random_streams"]["demand"]
    case.definition["simulation"]["seed"] = 43
    assert realize_disruptions(case)["windows"] != first["scenario_disruptions"]["windows"]


def test_model_order_and_new_unrelated_model():
    case = scenario()
    original = realize_disruptions(case)
    case.definition["disruption_models"].reverse()
    assert realize_disruptions(case) == original
    case.definition["disruption_models"].append(model("extra", [{"target_type": "node", "target": "F1"}]))
    other = realize_disruptions(case)
    assert [e for e in other["episodes"] if e["model_id"] != "extra"] == original["episodes"]


def test_group_outage_and_union_with_explicit():
    case = scenario("stochastic_control")
    case.definition["simulation"]["duration"] = 15
    case.definition["checkpoints"] = {}
    case.definition["disruption_models"] = [
        model("regional", [{"target_type": "node", "target": "A1"}, {"target_type": "node", "target": "A2"}]),
        model("local", [{"target_type": "node", "target": "A1"}], uptime=6, duration=4),
    ]
    case.definition["disruptions"] = [{"target_type": "node", "target": "A1", "start": 2, "duration": 2}]
    report = realize_disruptions(case)
    by_target = {key: [(w["start"], w["duration"]) for w in report["windows"] if w["target"] == key]
                 for key in ("A1", "A2")}
    assert by_target == {"A1": [(2, 8), (11, 3)], "A2": [(4, 3), (11, 3)]}
    assert len([e for e in report["episodes"] if e["model_id"] == "regional"]) == 2
    final = run_scenario(case)["scenario_snapshots"]["final"]["nodes"]
    assert final["A1"]["disruptions"] == 2 and final["A1"]["disrupted_time"] == 11
    assert final["A2"]["disruptions"] == 2 and final["A2"]["disrupted_time"] == 6


def test_facility_and_link_targets():
    case = scenario("multiproduct_control")
    case.definition["simulation"]["duration"] = 10
    case.definition["checkpoints"] = {}
    link = case.network["links"][0]["id"]
    case.definition["disruption_models"] = [model(targets=[
        {"target_type": "facility", "target": "W1"}, {"target_type": "link", "target": link}])]
    windows = realize_disruptions(case)["windows"]
    assert {(w["target_type"], w["target"]) for w in windows} == {
        ("node", "W1_C1"), ("node", "W1_C2"), ("link", link)}
    run = run_scenario(case)
    assert run["scenario_snapshots"]["final"]["links"][link]["disruptions"] == 1


@pytest.mark.parametrize("override", [
    {"id": ""}, {"targets": []}, {"targets": [{"target_type": "node", "target": "missing"}]},
    {"targets": [{"target_type": "node", "target": "B1"}] * 2},
    {"uptime": 0}, {"duration": {"distribution": "uniform", "low": 4, "high": 2}},
    {"severity": 0.5},
])
def test_invalid_models(override):
    case = scenario("stochastic_control")
    case.definition["disruption_models"] = [{**model(), **override}]
    with pytest.raises(ConfigError):
        realize_disruptions(case)


def test_duplicate_ids():
    case = scenario("stochastic_control")
    case.definition["disruption_models"] = [model(), model()]
    with pytest.raises(ConfigError, match="unique"):
        realize_disruptions(case)


def test_seed_required_for_random_disruption():
    case = scenario()
    case.definition["simulation"].pop("seed")
    case.network["simulation"].pop("seed")
    with pytest.raises(ConfigError, match="require simulation.seed"):
        realize_disruptions(case)


def test_experiment_reports_and_optional_match(tmp_path):
    configured = load_experiment(CONFIGS / "experiments" / "recurring_disruptions_paired.yaml")
    experiment = Experiment(configured.definition, (42, 43), configured.cases)
    result = run_experiment(experiment)
    assert len(result.schedules) == 4
    assert all(not p["matched_disruptions"] for p in result.pairs)
    output = write_results(result, tmp_path / "out")
    lines = [json.loads(line) for line in (output / "disruptions.jsonl").read_text().splitlines()]
    assert lines == result.schedules
    definition = {**configured.definition, "require_matched_disruptions": True}
    with pytest.raises(ConfigError, match="Unmatched disruptions"):
        run_experiment(Experiment(definition, (42,), configured.cases))
    case = scenario()
    alternative = deepcopy(case)
    alternative.definition["name"] = "other_policy"
    definition["baseline"] = case.definition["name"]
    matched = run_experiment(Experiment(definition, (42,), (("a", case), ("b", alternative))))
    assert matched.pairs[0]["matched_disruptions"]
