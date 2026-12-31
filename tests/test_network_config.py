"""Equivalence and validation tests for the YAML adapter."""
from copy import deepcopy
from pathlib import Path

import pytest

from scsim.experiments import alternative_sourcing, basic_inventory, manufacturing
from scsim.network_config import ConfigError, build_network, load_config, run_config, SUMMARY_KEYS


CONFIGS = Path(__file__).resolve().parents[1] / "configs"


@pytest.mark.parametrize(("name", "baseline"), [
    ("basic_inventory", basic_inventory.run_sim),
    ("manufacturing", manufacturing.run_sim),
    ("alternative_sourcing", alternative_sourcing.run_sim),
])
def test_matches_python_experiment(name, baseline):
    config = load_config(CONFIGS / f"{name}.yaml")
    result = run_config(config)
    expected = baseline()
    for key in (*SUMMARY_KEYS, "transportation_cost", "demand_by_site",
                "fulfillment_received_by_site", "inventory_waste", "shortage"):
        assert result[key] == expected[key], key
    if name == "alternative_sourcing":
        assert alternative_sourcing.supplier_orders(result) == alternative_sourcing.supplier_orders(expected)


@pytest.mark.parametrize("scenario", ["a2_first", "cost_reversed"])
def test_yaml_sourcing_variants(scenario):
    definition = load_config(CONFIGS / "alternative_sourcing.yaml")
    links = definition["links"]
    if scenario == "a2_first":
        links[0], links[1] = links[1], links[0]
    else:
        links[0]["cost"], links[1]["cost"] = links[1]["cost"], links[0]["cost"]
    result = run_config(definition)
    expected = alternative_sourcing.run_sim(scenario)
    assert alternative_sourcing.supplier_orders(result) == alternative_sourcing.supplier_orders(expected)
    for key in SUMMARY_KEYS:
        assert result[key] == expected[key], key


def test_fresh_network_and_repeatability():
    config = load_config(CONFIGS / "manufacturing.yaml")
    original = deepcopy(config)
    first = run_config(config)
    second = run_config(config)
    assert first["env"] is not second["env"]
    assert first["nodes"]["F1"] is not second["nodes"]["F1"]
    assert config == original
    for key in SUMMARY_KEYS:
        assert first[key] == second[key]


@pytest.mark.parametrize(("section", "index", "key", "value", "message"), [
    ("nodes", 1, "id", "S1", "duplicate id"),
    ("nodes", 1, "capacity", 10, "initial_level exceeds"),
    ("nodes", 1, "replenishment", {"type": "other", "s": 10, "S": 20}, "only ss"),
    ("links", 0, "source", "missing", "unknown nodes"),
    ("links", 0, "lead_time", -1, "invalid numeric"),
    ("demands", 0, "order_interval", 0, "invalid numeric"),
    ("demands", 0, "typo", 1, "unknown"),
])
def test_invalid_config(section, index, key, value, message):
    config = load_config(CONFIGS / "basic_inventory.yaml")
    config[section][index][key] = value
    with pytest.raises(ConfigError, match=message):
        build_network(config)


def test_missing_material():
    config = load_config(CONFIGS / "manufacturing.yaml")
    config["products"][0]["bill_of_materials"]["missing"] = 1
    with pytest.raises(ConfigError, match="unknown materials"):
        build_network(config)


@pytest.mark.parametrize("contents", [
    "schema_version: 1\nschema_version: 2\n",
    "!!python/object/apply:os.system ['echo unsafe']",
])
def test_unsafe_or_ambiguous_yaml(tmp_path, contents):
    path = tmp_path / "invalid.yaml"
    path.write_text(contents)
    with pytest.raises(ConfigError):
        load_config(path)


def test_cross_section_duplicate_id():
    config = load_config(CONFIGS / "basic_inventory.yaml")
    config["links"][0]["id"] = "S1"
    with pytest.raises(ConfigError, match="Duplicate network id"):
        build_network(config)


def test_empty_link_list():
    config = load_config(CONFIGS / "basic_inventory.yaml")
    config["links"] = []
    with pytest.raises(ConfigError, match="links: at least one"):
        build_network(config)
