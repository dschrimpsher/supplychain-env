"""Synthetic topology scaling and benchmark export smoke tests."""
import csv
import json
from pathlib import Path

import networkx as nx
import pytest

from scsim.benchmark import benchmark, generate_regional_network, write_benchmark
from scsim.config_validation import ConfigError
from scsim.network_config import load_config

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


@pytest.fixture
def reference():
    return load_config(CONFIGS / "stochastic_reference.yaml")


@pytest.mark.parametrize("sites", [13, 50, 200, 1000])
def test_exact_size_and_shared_supplier_connectivity(reference, sites):
    generated = generate_regional_network(reference, sites)
    regions, extra = divmod(sites - 3, 10)
    assert len(generated["nodes"]) == sites
    assert len(generated["links"]) == 23 * regions + 2 * extra
    assert len(generated["demands"]) == 4 * regions + extra
    graph = nx.DiGraph((link["source"], link["sink"]) for link in generated["links"])
    assert len(graph) == sites and nx.is_weakly_connected(graph)
    assert len(list(graph.successors("B1"))) == 3 * regions
    assert sum(node["node_type"] == "supplier" for node in generated["nodes"]) == 3
    assert generated == generate_regional_network(reference, sites)
    assert len(reference["nodes"]) == 13


@pytest.mark.parametrize("sites", [0, 12, True, 13.5])
def test_invalid_size(reference, sites):
    with pytest.raises(ConfigError):
        generate_regional_network(reference, sites)


def test_smoke_matched_runs_and_exports(reference, tmp_path):
    rows = benchmark(reference, [13], horizon=3, decision_interval=2)
    assert len(rows) == 2
    assert rows[0]["steps"] == rows[1]["steps"] == 2
    assert rows[0]["network_sha256"] == rows[1]["network_sha256"]
    assert rows[0]["demand_fingerprint"] == rows[1]["demand_fingerprint"]
    assert rows[0]["offered_units"] > 0
    assert all(row["total_seconds"] > 0 and row["python_peak_mib"] is None for row in rows)
    output = write_benchmark(rows, tmp_path / "bench", reference, trace_memory=False)
    with (output / "benchmark.csv").open(newline="") as stream:
        assert len(list(csv.DictReader(stream))) == 2
    assert json.loads((output / "manifest.json").read_text())["runs"] == rows
    with pytest.raises(FileExistsError):
        write_benchmark(rows, output, reference, trace_memory=False)


def test_optional_traced_memory(reference):
    rows = benchmark(reference, [13], horizon=1, cases=("control",), trace_memory=True)
    assert rows[0]["python_peak_mib"] > 0
