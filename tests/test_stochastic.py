"""Seeded stochastic inputs, independent streams, and scenario replay."""
from copy import deepcopy
from pathlib import Path
import random

import pytest

from scsim.distributions import StreamRegistry
from scsim.network_config import ConfigError, build_network, load_config, run_config
from scsim.scenario_config import load_scenario, run_scenario


CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def load(name="control"):
    return load_scenario(CONFIGS / "scenarios" / f"stochastic_{name}.yaml")


def run(name="control", seed=42):
    scenario = load(name)
    scenario.definition["simulation"]["seed"] = seed
    return run_scenario(scenario)


@pytest.mark.parametrize(("spec", "legal"), [
    ({"distribution": "uniform", "low": 1.0, "high": 3.0}, lambda x: 1 <= x <= 3),
    ({"distribution": "discrete_uniform", "low": 2, "high": 6}, lambda x: type(x) is int and 2 <= x <= 6),
    ({"distribution": "triangular", "low": 1, "mode": 2, "high": 4}, lambda x: 1 <= x <= 4),
    ({"distribution": "exponential", "mean": 2}, lambda x: x > 0),
    ({"distribution": "empirical", "values": [1, 3, 9]}, lambda x: x in (1, 3, 9)),
])
def test_distribution_support_and_seeded_replay(spec, legal):
    a, b = StreamRegistry(42), StreamRegistry(42)
    first = a.model(spec, "demand", "D1", "order_quantity")
    second = b.model(spec, "demand", "D1", "order_quantity")
    # Repeated constructor probes must not advance the simulation stream.
    preview = first()
    assert first() == preview
    assert first.draw_count == 0
    a.arm()
    b.arm()
    samples = [first() for _ in range(50)]
    assert samples == [second() for _ in range(50)]
    assert samples[0] == preview
    assert len(set(samples)) > 1
    assert all(legal(value) for value in samples)
    assert a.statistics() == b.statistics()


def test_constant_inputs_have_no_random_streams():
    registry = StreamRegistry(None)
    scalar = registry.model(5, "demand", "D1", "order_quantity")
    explicit = registry.model({"distribution": "constant", "value": 5}, "demand", "D2", "order_quantity")
    registry.arm()
    assert scalar() == explicit() == 5
    assert registry.statistics() == {}


def test_streams_independent_of_order_and_unrelated_draws():
    distribution = {"distribution": "discrete_uniform", "low": 1, "high": 100}
    first, second = StreamRegistry(4), StreamRegistry(4)
    a = first.model(distribution, "demand", "D1", "order_quantity")
    unrelated = second.model(distribution, "link", "L1", "lead_time")
    other = second.model(distribution, "demand", "D2", "order_quantity")
    b = second.model(distribution, "demand", "D1", "order_quantity")
    first.arm()
    second.arm()
    values = []
    for _ in range(20):
        unrelated()
        unrelated()
        other()
        values.append(b())
    assert values == [a() for _ in range(20)]
    assert first.statistics()["demand"]["D1"] == second.statistics()["demand"]["D1"]
    assert second.statistics()["demand"]["D1"] != second.statistics()["demand"]["D2"]


def test_constructor_has_not_consumed_random_draws():
    data = load().network
    network = build_network(data)
    stats = network["random_streams"].statistics()
    assert all(field["draw_count"] == 0
               for kind in stats.values() for entity in kind.values() for field in entity.values())
    assert network["random_seed"] == 42


def test_same_seed_same_scenario_and_no_global_rng_mutation():
    state = random.getstate()
    scenario = load()
    original = deepcopy(scenario)
    first = run_scenario(scenario)
    second = run_scenario(scenario)
    assert random.getstate() == state
    assert scenario == original
    assert first["env"] is not second["env"]
    assert first["scenario_seed"] == 42
    assert first["scenario_snapshots"] == second["scenario_snapshots"]
    assert first["demand_by_customers"] == [254, 1283]
    assert first["fulfillment_received_by_customers"] == [250, 1260]


def test_shared_material_failure_replays_identical_exogenous_demand():
    control, disrupted = run(), run("shared_material_failure")
    assert disrupted["demand_by_customers"] == control["demand_by_customers"] == [254, 1283]
    assert disrupted["fulfillment_received_by_customers"] == [233, 1152]
    assert disrupted["lost_sales"] == [21, 131]
    for phase, snapshot in control["scenario_snapshots"].items():
        other = disrupted["scenario_snapshots"][phase]
        assert snapshot["random_streams"]["demand"] == other["random_streams"]["demand"]
        for stream in snapshot["demands"]:
            assert snapshot["demands"][stream]["demand_placed"] == other["demands"][stream]["demand_placed"]
    # Unused alternate links have zero true draws, despite native probes.
    assert control["scenario_snapshots"]["after"]["random_streams"]["link"]["L_A2_F1"]["lead_time"]["draw_count"] == 0


def test_different_seed_changes_exogenous_demand_and_is_replayable():
    first, second = run(seed=42), run(seed=43)
    assert first["demand_by_customers"] != second["demand_by_customers"]
    assert second["demand_by_customers"] == [258, 1330]
    assert second["scenario_snapshots"] == run(seed=43)["scenario_snapshots"]


def test_network_seed_is_used_without_scenario_override():
    scenario = load()
    scenario.definition["simulation"].pop("seed")
    assert run_scenario(scenario)["scenario_seed"] == 42
    data = scenario.network
    assert run_config(data, seed=0)["random_seed"] == 0


def test_stochastic_network_requires_seed_at_build_time():
    scenario = load()
    scenario.network["simulation"].pop("seed")
    with pytest.raises(ConfigError, match="Stochastic inputs require"):
        build_network(scenario.network)
    assert run_scenario(scenario)["scenario_seed"] == 42


@pytest.mark.parametrize("spec", [
    {"distribution": "normal", "mean": 1, "sd": 2},
    {"distribution": "uniform", "low": 2, "high": 1},
    {"distribution": "uniform", "low": 0, "high": 2},
    {"distribution": "uniform", "low": 1, "high": 2, "typo": 1},
    {"distribution": "discrete_uniform", "low": 1.5, "high": 4},
    {"distribution": "triangular", "low": 1, "mode": 5, "high": 4},
    {"distribution": "exponential", "mean": 0},
    {"distribution": "empirical", "values": []},
    {"distribution": "empirical", "values": [1, 0]},
    {"distribution": "constant", "value": float("inf")},
])
def test_invalid_distribution_rejected(spec):
    config = load().network
    config["demands"][0]["order_interval"] = spec
    with pytest.raises(ConfigError):
        build_network(config)
