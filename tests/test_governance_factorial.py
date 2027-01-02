"""The factorial comparison uses within-seed contrasts and unchanged controls."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import csv
import json

import pytest

from scsim.config_validation import ConfigError
from scsim.environment import replay_episode
from scsim.experiment_config import load_experiment
from scsim.experiments.governance_factorial import (
    CELLS, METRICS, EFFECTS, factorial_contrasts, policy_factory,
    run_factorial, validate_factorial, write_factorial,
)

EXPERIMENT = Path(__file__).resolve().parents[1] / "configs/experiments/governance_factorial.yaml"


def test_signal_policy_has_no_oracle_and_attempts_once():
    policy = policy_factory({"scenario": "factorial_a1_v1"})
    assert policy({"nodes": {}}) == []
    assert policy({"nodes": {"A1": {"status": "active"}}}) == []
    result = policy({"nodes": {"A1": {"status": "inactive"}}})
    assert [r["action"] for r in result] == ["qualify", "activate"]
    assert policy({"nodes": {"A1": {"status": "inactive"}}}) == []
    assert policy_factory({})({"nodes": {"A1": {"status": "inactive"}}}) == result


def test_factorial_paired_run_and_exports(tmp_path):
    experiment = load_experiment(EXPERIMENT)
    experiment = replace(experiment, seeds=(42, 43))
    result, contrasts, summaries = run_factorial(experiment)
    assert len(result.runs) == 8 and len(result.episodes) == 8
    assert len(contrasts) == 2 * len(METRICS) * len(EFFECTS)
    for offset in (0, 4):
        a, b, c, d = result.runs[offset:offset+4]
        assert len({r["demand_fingerprint"] for r in (a,b,c,d)}) == 1
        assert len({r["disruption_fingerprint"] for r in (a,b,c,d)}) == 1
        assert a["customer_fulfilled_units"] == b["customer_fulfilled_units"] == c["customer_fulfilled_units"]
        assert d["customer_fill_rate_pct"] == 100
        assert [r["external_accepted_actions"] for r in (a,b,c,d)] == [0,0,0,2]
        assert [r["external_denied_actions"] for r in (a,b,c,d)] == [0,0,2,0]
        assert result.episodes[offset+3]["audit"]["external_actions"][0]["time"] == 13
    assert replay_episode(result.episodes[3]) == result.episodes[3]
    output = write_factorial(result, contrasts, summaries, tmp_path / "results")
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["factorial"]["replication_unit"] == "one matched four-arm seed block"
    with (output / "factorial_summary.csv").open() as f:
        assert len(list(csv.DictReader(f))) == len(METRICS) * len(EFFECTS)


def synthetic():
    return [{"scenario": name, "seed": 1, "demand_fingerprint": "d",
             "disruption_fingerprint": "x", **{metric: value for metric in METRICS}}
            for name, value in zip(CELLS.values(), (10, 12, 13, 20))]


def test_factorial_contrast_arithmetic():
    rows, summaries = factorial_contrasts(synthetic())
    by_effect = {r["effect"]: r["contrast"] for r in rows if r["metric"] == METRICS[0]}
    assert by_effect == {"authority_when_hidden": 2, "authority_when_visible": 7,
                         "visibility_when_restricted": 3, "visibility_when_authorized": 8,
                         "authority_main": 4.5, "visibility_main": 5.5, "interaction": 5}
    assert all(r["ci95_low"] is None for r in summaries)


@pytest.mark.parametrize("kind", ["missing", "duplicate", "mismatch", "unknown"])
def test_invalid_matched_blocks(kind):
    runs = synthetic()
    if kind == "missing":
        runs.pop()
    elif kind == "duplicate":
        runs.append(runs[0])
    elif kind == "mismatch":
        runs[0]["demand_fingerprint"] = "different"
    else:
        runs[0]["scenario"] = "unexpected"
    with pytest.raises(ConfigError):
        factorial_contrasts(runs)


@pytest.mark.parametrize("kind", ["other_input", "authority", "visibility", "unmatched"])
def test_factorial_rejects_confounding_configuration(kind):
    exp = load_experiment(EXPERIMENT)
    case = exp.cases[3][1]
    if kind == "other_input":
        case.definition["sourcing"]["actions"][0]["at"] = 25
    elif kind == "authority":
        case.definition["sourcing"]["authorities"]["local_planner"] = {}
    elif kind == "visibility":
        case.definition["visibility"]["actors"]["local_planner"]["nodes"]["A1"] = ["inventory"]
    else:
        exp.definition["require_matched_disruptions"] = False
    with pytest.raises(ConfigError):
        validate_factorial(exp)
