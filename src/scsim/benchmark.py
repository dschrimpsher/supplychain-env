"""Synthetic connected regional-network scale benchmark (no empirical claims)."""
import argparse
import csv
from copy import deepcopy
import gc
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import math
import os
from pathlib import Path
import platform
import time
import tracemalloc

from scsim.config_validation import ConfigError, number, validate_seed
from scsim.environment import SupplyChainEnv
from scsim.network_config import load_config, validate
from scsim.scenario_config import Scenario


def _hash(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def generate_regional_network(reference, sites, *, duration=60, seed=42):
    """Scale the checked 13-site reference: shared A1/A2/B1, regional downstream cells."""
    if type(sites) is not int or sites < 13:
        raise ConfigError("sites: expected integer >= 13")
    number(duration, "duration", True)
    validate_seed(seed)
    validate(reference)
    global_ids = {"A1", "A2", "B1"}
    region_ids = {"F1", "F2", "F3", "W1", "W2", "W3", "R1", "R2", "R3", "R4"}
    indexed = {node["id"]: node for node in reference["nodes"]}
    if (set(indexed) != global_ids | region_ids or
            any(indexed[k]["node_type"] != "supplier" for k in global_ids) or
            len(reference["demands"]) != 4 or
            {d["demand_node"] for d in reference["demands"]} != {"R1", "R2", "R3", "R4"} or
            reference.get("facilities") or len(reference["links"]) != 23):
        raise ConfigError("Expected the 13-site reference network template")
    regions, extras = divmod(sites - 3, 10)
    scale = math.ceil((sites - 3) / 10)
    result = {key: deepcopy(value) for key, value in reference.items()
              if key not in ("nodes", "links", "demands", "facilities", "simulation")}
    result.update(simulation={"duration": duration, "seed": seed}, nodes=[], links=[], demands=[])
    for node in reference["nodes"]:
        if node["id"] in global_ids:
            item = deepcopy(node)
            item["capacity"] *= scale
            item["initial_level"] *= scale
            result["nodes"].append(item)
    for material in result.get("materials", []):
        material["extraction_quantity"] *= scale

    def prefix(region, key):
        return key if key in global_ids else f"G{region:04d}_{key}"

    for region in range(regions):
        for node in reference["nodes"]:
            if node["id"] not in global_ids:
                item = deepcopy(node)
                item["id"] = prefix(region, node["id"])
                item["name"] = item["id"]
                result["nodes"].append(item)
        for link in reference["links"]:
            item = deepcopy(link)
            item["id"] = prefix(region, link["id"])
            item["source"] = prefix(region, link["source"])
            item["sink"] = prefix(region, link["sink"])
            result["links"].append(item)
        for demand in reference["demands"]:
            item = deepcopy(demand)
            item["id"] = prefix(region, demand["id"])
            item["name"] = item["id"]
            item["demand_node"] = prefix(region, demand["demand_node"])
            result["demands"].append(item)
    # Exact size, spread the fewer than ten remaining retailers over the cells.
    template_demand = next(demand for demand in reference["demands"] if demand["demand_node"] == "R1")
    retailer_links = [link for link in reference["links"] if link["sink"] == "R1"]
    for index in range(extras):
        region = index % regions
        key = f"RX{index:02d}"
        retailer = deepcopy(indexed["R1"])
        retailer.update(id=prefix(region, key), name=prefix(region, key))
        result["nodes"].append(retailer)
        demand = deepcopy(template_demand)
        demand.update(id=prefix(region, "D_" + key), name=prefix(region, "D_" + key),
                      demand_node=retailer["id"])
        result["demands"].append(demand)
        for link_index, link in enumerate(retailer_links):
            item = deepcopy(link)
            item.update(id=prefix(region, f"L_{key}_{link_index}"),
                        source=prefix(region, link["source"]), sink=retailer["id"])
            result["links"].append(item)
    validate(result)
    return result


def benchmark(reference, sites, *, horizon=60, decision_interval=5, seed=42,
              cases=("control", "shared_supplier_outage"), repeats=1, trace_memory=False):
    """Time fresh builds and complete stepped episodes; optional Python heap tracing."""
    number(horizon, "horizon", True)
    number(decision_interval, "decision_interval", True)
    validate_seed(seed)
    if type(repeats) is not int or repeats <= 0:
        raise ConfigError("repeats: expected positive integer")
    if (not isinstance(sites, (list, tuple)) or not sites or
            any(type(site) is not int or site < 13 for site in sites)):
        raise ConfigError("sites: expected site counts >= 13")
    if len(set(sites)) != len(sites):
        raise ConfigError("sites: duplicate count")
    if (not isinstance(cases, (list, tuple)) or not cases or
            any(not isinstance(case, str) or case not in ("control", "shared_supplier_outage") for case in cases) or
            len(set(cases)) != len(cases)):
        raise ConfigError("cases: expected distinct supported cases")
    if type(trace_memory) is not bool:
        raise ConfigError("trace_memory: expected boolean")
    rows = []
    for count in sites:
        network = generate_regional_network(reference, count, duration=horizon, seed=seed)
        network_hash = _hash(network)
        reference_fingerprint = None
        for case in cases:
            disruption = ([] if case == "control" else [
                {"target_type": "node", "target": "B1",
                 "start": horizon / 3, "duration": horizon / 2}])
            definition = {"schema_version": 1, "name": f"scale_{count}_{case}",
                          "network": "generated:regional-v1", "simulation": {"duration": horizon, "seed": seed},
                          "disruptions": disruption}
            for repetition in range(1, repeats + 1):
                gc.collect()
                if trace_memory:
                    if tracemalloc.is_tracing():
                        raise ConfigError("trace_memory: Python heap tracing is already active")
                    tracemalloc.start()
                try:
                    cpu_start = time.process_time()
                    start = time.perf_counter()
                    env = SupplyChainEnv(Scenario(definition, network))
                    env.reset(seed)
                    built = time.perf_counter()
                    steps = 0
                    while not env.done:
                        env.step([], decision_interval)
                        steps += 1
                    report = env.get_metrics()["resilience"]
                    end = time.perf_counter()
                    cpu = time.process_time() - cpu_start
                    peak = tracemalloc.get_traced_memory()[1] / (1024 * 1024) if trace_memory else None
                finally:
                    if trace_memory:
                        tracemalloc.stop()
                fingerprint = _hash(report["demand_fingerprints"])
                if reference_fingerprint is None:
                    reference_fingerprint = fingerprint
                if fingerprint != reference_fingerprint:
                    raise RuntimeError(f"Unmatched offered demand across benchmark runs for {count} sites")
                m = report["metrics"]
                rows.append({
                    "sites": count, "regions": (count - 3) // 10, "links": len(network["links"]),
                    "demand_streams": len(network["demands"]), "case": case, "repeat": repetition,
                    "seed": seed, "horizon": horizon, "decision_interval": decision_interval,
                    "steps": steps, "network_sha256": network_hash, "demand_fingerprint": fingerprint,
                    "offered_units": m["customer_demand_units"], "fulfilled_units": m["customer_fulfilled_units"],
                    "fill_rate_pct": m["customer_fill_rate_pct"], "build_seconds": built - start,
                    "step_seconds": end - built, "total_seconds": end - start, "cpu_seconds": cpu,
                    "python_peak_mib": peak,
                })
                del env, report
    return rows


def write_benchmark(rows, output, reference, *, trace_memory):
    if not rows:
        raise ConfigError("No benchmark runs to export")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    with (output / "benchmark.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    packages = {}
    for name in ("SupplyNetPy", "simpy", "networkx", "numpy", "PyYAML", "supplychain-env"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    manifest = {
        "schema_version": 1, "template_sha256": _hash(reference),
        "template": reference, "generator": "regional-v1",
        "python": platform.python_version(), "platform": platform.platform(),
        "logical_cpu_count": os.cpu_count(), "packages": packages,
        "trace_memory": trace_memory,
        "scope": "Synthetic connected shared-supplier topology; native policies, no-op external steps",
        "timing": "Wall-clock perf_counter, process CPU time; includes controller creation/reset, stepped state copies and final resilience evaluation; excludes network template generation and file export",
        "memory": "Optional Python traced allocation peak; not process RSS, tracing changes timing",
        "outage": "B1 from horizon/3 for horizon/2",
        "runs": rows,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n",
                                          encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=Path("configs/stochastic_reference.yaml"))
    parser.add_argument("--sites", type=int, nargs="+", default=[50, 200, 1000])
    parser.add_argument("--horizon", type=float, default=60)
    parser.add_argument("--decision-interval", type=float, default=5)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--trace-memory", action="store_true")
    parser.add_argument("--case", choices=["both", "control", "shared_supplier_outage"], default="both")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.output.exists():
            raise ConfigError(f"Output directory already exists: {args.output}")
        reference = load_config(args.reference)
        cases = ("control", "shared_supplier_outage") if args.case == "both" else (args.case,)
        rows = benchmark(reference, args.sites, horizon=args.horizon, decision_interval=args.decision_interval,
                         seed=args.seed, cases=cases, repeats=args.repeats, trace_memory=args.trace_memory)
        write_benchmark(rows, args.output, reference, trace_memory=args.trace_memory)
    except (ConfigError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps([{"sites": r["sites"], "case": r["case"], "repeat": r["repeat"],
                       "seconds": round(r["total_seconds"], 3), "fill_rate_pct": r["fill_rate_pct"]}
                      for r in rows], indent=2))


if __name__ == "__main__":
    main()
