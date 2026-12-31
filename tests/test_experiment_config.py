"""Paired experiment configuration, statistics, replay and exports."""
import csv
import json
from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from scsim import experiment_config as runner
from scsim.config_validation import ConfigError

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def make_experiment(tmp_path, **overrides):
    definition = {
        "schema_version": 1,
        "name": "two_seed_test",
        "baseline": "stochastic_control",
        "seeds": [42, 43],
        "scenarios": [
            str(CONFIGS / "scenarios" / "stochastic_control.yaml"),
            str(CONFIGS / "scenarios" / "stochastic_shared_material_failure.yaml"),
        ],
    }
    definition.update(overrides)
    path = tmp_path / "experiment.yaml"
    path.write_text(yaml.safe_dump(definition), encoding="utf-8")
    return runner.load_experiment(path)


@pytest.fixture(scope="module")
def replicated(tmp_path_factory):
    experiment = make_experiment(tmp_path_factory.mktemp("paired"))
    return experiment, runner.run_experiment(experiment)


def test_example_configuration():
    experiment = runner.load_experiment(CONFIGS / "experiments/shared_material_paired.yaml")
    assert experiment.seeds == tuple(range(42, 72))
    assert len(experiment.cases) == 2


@pytest.mark.parametrize("overrides", [
    {"seeds": [42, 42]}, {"seeds": []}, {"seeds": [-1]}, {"seeds": [True]},
    {"replications": 2}, {"baseline": "nonexistent"}, {"schema_version": True},
    {"scenarios": ["one.yaml"]},
    {"scenarios": [str(CONFIGS / "scenarios/stochastic_control.yaml")] * 2},
])
def test_invalid_configuration(tmp_path, overrides):
    with pytest.raises(ConfigError):
        make_experiment(tmp_path, **overrides)


def test_incompatible_demand_model(tmp_path):
    path = CONFIGS / "scenarios/stochastic_shared_material_failure.yaml"
    definition = yaml.safe_load(path.read_text())
    network = yaml.safe_load((CONFIGS / "stochastic_reference.yaml").read_text())
    network["demands"][0]["order_quantity"] = 15
    new_network = tmp_path / "different_network.yaml"
    new_network.write_text(yaml.safe_dump(network))
    definition["network"] = str(new_network)
    scenario = tmp_path / "altered.yaml"
    scenario.write_text(yaml.safe_dump(definition))
    with pytest.raises(ConfigError, match="identical demand IDs and models"):
        make_experiment(tmp_path, scenarios=[
            str(CONFIGS / "scenarios/stochastic_control.yaml"), str(scenario)])


def test_paired_demand_and_difference(replicated):
    _, result = replicated
    assert len(result.runs) == 4
    assert len(result.pairs) == 2
    for control, disrupted in zip(result.runs[::2], result.runs[1::2]):
        assert control["seed"] == disrupted["seed"]
        assert control["demand_fingerprint"] == disrupted["demand_fingerprint"]
        assert control["customer_demand_units"] == disrupted["customer_demand_units"]
    assert result.runs[0]["demand_fingerprint"] != result.runs[2]["demand_fingerprint"]
    assert [p["customer_fulfilled_units"] for p in result.pairs] == [-108, -28]
    assert result.pairs[0]["customer_fill_rate_pct"] == pytest.approx(-108 / 1283 * 100)
    row = next(r for r in result.paired_summary if r["metric"] == "customer_fulfilled_units")
    assert row["n"] == 2
    assert row["mean"] == -68
    assert row["stddev"] == pytest.approx(56.56854249)


def test_repeatability_and_inputs_unchanged(replicated):
    experiment, result = replicated
    original = deepcopy(experiment)
    rerun = runner.run_experiment(experiment)
    assert experiment == original
    assert (rerun.runs, rerun.summary, rerun.pairs, rerun.paired_summary) == (
        result.runs, result.summary, result.pairs, result.paired_summary)


def test_reject_unmatched_demand(tmp_path, monkeypatch):
    experiment = make_experiment(tmp_path)
    fingerprints = iter(["control", "different"])
    monkeypatch.setattr(runner, "_demand_fingerprint", lambda _: next(fingerprints))
    with pytest.raises(ConfigError, match="Unmatched customer demand at seed 42"):
        runner.run_experiment(experiment)


def test_summary_statistics():
    row = runner.summarize([1, 2, 3])
    assert row["n"] == 3
    assert row["mean"] == 2
    assert row["stddev"] == 1
    assert row["ci95_low"] == pytest.approx(2 - 4.302653 / 3**0.5)
    assert row["ci95_high"] == pytest.approx(2 + 4.302653 / 3**0.5)
    assert row["critical_df"] == 2
    assert runner.summarize(range(34))["critical_df"] == 30
    assert runner.summarize([1, 1])["ci95_high"] == 1


def test_undefined_and_single_replication_statistics():
    assert runner.summarize([None])["n"] == 0
    assert runner.summarize([None])["mean"] is None
    row = runner.summarize([None, 8])
    assert row["n"] == 1 and row["mean"] == 8
    assert row["stddev"] is None and row["ci95_low"] is None and row["ci95_high"] is None


def test_export_manifest_and_no_overwrite(tmp_path, replicated):
    _, result = replicated
    output = runner.write_results(result, tmp_path / "output")
    expected = {"runs.csv": 4, "summary.csv": 2 * len(runner.METRICS),
                "pairs.csv": 2, "paired_summary.csv": len(runner.METRICS)}
    for filename, count in expected.items():
        with (output / filename).open(newline="") as stream:
            assert len(list(csv.DictReader(stream))) == count
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["effective_seeds"] == [42, 43]
    assert manifest["difference_direction"] == "scenario minus baseline"
    for case in manifest["scenario_inputs"].values():
        assert case["scenario_sha256"] == runner._sha(case["scenario"])
        assert case["network_sha256"] == runner._sha(case["network"])
    with pytest.raises(FileExistsError):
        runner.write_results(result, output)
