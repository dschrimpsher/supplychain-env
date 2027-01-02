"""Matched 2x2 authority x visibility pilot with a fixed reactive policy."""
import argparse
import csv
from copy import deepcopy
from pathlib import Path

from scsim.config_validation import ConfigError
from scsim.experiment_config import load_experiment, run_experiment, summarize, write_results

ACTOR = "local_planner"
POLICY_ID = "observe-a1-outage-once-v1"
CELLS = {(0, 0): "factorial_a0_v0", (1, 0): "factorial_a1_v0",
         (0, 1): "factorial_a0_v1", (1, 1): "factorial_a1_v1"}
METRICS = ("customer_fill_rate_pct", "customer_unfulfilled_units",
           "resilience_deficit_pp_time", "resilience_transport_order_cost")
# Cell order: neither, authority alone, visibility alone, both.
EFFECTS = {
    "authority_when_hidden": (-1, 1, 0, 0),
    "authority_when_visible": (0, 0, -1, 1),
    "visibility_when_restricted": (-1, 0, 1, 0),
    "visibility_when_authorized": (0, -1, 0, 1),
    "authority_main": (-0.5, 0.5, -0.5, 0.5),
    "visibility_main": (-0.5, -0.5, 0.5, 0.5),
    "interaction": (1, -1, -1, 1),
}


def policy_factory(_description):
    """One attempt on first observed upstream failure, independent of treatment label.

    Explicitly signal-dependent: no local inventory fallback, learning, or
    hidden oracle. Unauthorized requests are allowed to reach the audit.
    """
    attempted = False

    def policy(observation):
        nonlocal attempted
        if attempted or observation["nodes"].get("A1", {}).get("status") != "inactive":
            return []
        attempted = True
        return [{"type": "sourcing", "link": "LA2", "action": action}
                for action in ("qualify", "activate")]

    return policy


def validate_factorial(experiment):
    """Refuse accidental changes outside the two treatment factors."""
    cases = {s.definition["name"]: s for _, s in experiment.cases}
    if len(cases) != 4 or set(cases) != set(CELLS.values()):
        raise ConfigError("factorial requires exactly the four named cells")
    if not experiment.definition.get("require_matched_disruptions"):
        raise ConfigError("factorial requires matched disruptions")
    common = None
    network = None
    for (authority, visibility), name in CELLS.items():
        s = cases[name]
        d = deepcopy(s.definition)
        d.pop("name")
        try:
            grant = d["sourcing"]["authorities"].pop(ACTOR)
            signal = d["visibility"]["actors"][ACTOR]["nodes"].pop("A1", None)
        except KeyError as exc:
            raise ConfigError("factorial requires explicit local actor scopes") from exc
        expected = {"LA2": ["qualify", "activate"]} if authority else {}
        if grant != expected or signal != (["status"] if visibility else None):
            raise ConfigError(f"factorial treatment mismatch in {name}")
        if common is None:
            common, network = d, s.network
        elif d != common or s.network != network:
            raise ConfigError(f"factorial uncontrolled input difference in {name}")


def factorial_contrasts(runs):
    """Compute per-seed contrasts; never treat four correlated arms as independent."""
    blocks = {}
    for row in runs:
        key = (row["seed"], row["scenario"])
        if key in blocks or row["scenario"] not in CELLS.values():
            raise ConfigError("factorial duplicate or unknown cell")
        blocks[key] = row
    if not blocks:
        raise ConfigError("factorial requires runs")
    rows = []
    for seed in sorted({key[0] for key in blocks}):
        try:
            cells = [blocks[(seed, name)] for name in CELLS.values()]
        except KeyError as exc:
            raise ConfigError("factorial incomplete seed block") from exc
        for key in ("demand_fingerprint", "disruption_fingerprint"):
            if len({r[key] for r in cells}) != 1:
                raise ConfigError(f"factorial {key} mismatch at seed {seed}")
        for metric in METRICS:
            values = [r[metric] for r in cells]
            for effect, weights in EFFECTS.items():
                estimate = (sum(w * v for w, v in zip(weights, values))
                            if all(v is not None for v in values) else None)
                rows.append({"seed": seed, "metric": metric, "effect": effect, "contrast": estimate})
    summaries = [{"metric": metric, "effect": effect, **summarize(
        [r["contrast"] for r in rows if r["metric"] == metric and r["effect"] == effect])}
                 for metric in METRICS for effect in EFFECTS]
    return rows, summaries


def run_factorial(experiment):
    validate_factorial(experiment)
    result = run_experiment(experiment, policy_factory=policy_factory,
                            decision_interval=1, actor=ACTOR,
                            run_scripted_actions=True, policy_id=POLICY_ID)
    rows, summaries = factorial_contrasts(result.runs)
    result.manifest["factorial"] = {
        "cells": [{"authority": a, "visibility": v, "scenario": name}
                  for (a, v), name in CELLS.items()],
        "contrast_cell_order": list(CELLS.values()),
        "contrast_weights": EFFECTS,
        "metrics": list(METRICS),
        "replication_unit": "one matched four-arm seed block",
        "intervals": "nominal paired Student t intervals; not multiplicity adjusted",
        "policy": "one qualification/activation attempt on first observed A1 disruption; common scripted procurement fallback",
    }
    return result, rows, summaries


def write_factorial(result, contrasts, summaries, output):
    path = write_results(result, output)
    for name, rows in (("factorial_contrasts.csv", contrasts), ("factorial_summary.csv", summaries)):
        with (path / name).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result, contrasts, summaries = run_factorial(load_experiment(args.experiment))
        output = write_factorial(result, contrasts, summaries, args.output)
    except (ConfigError, OSError) as exc:
        parser.error(str(exc))
    print(f"{len(result.runs)} runs, {len({r['seed'] for r in result.runs})} matched four-arm blocks -> {output}")


if __name__ == "__main__":
    main()
