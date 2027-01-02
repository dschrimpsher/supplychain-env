"""Run paired scenario replications and export auditable research summaries."""
import argparse
from copy import deepcopy
import csv
from dataclasses import dataclass
import hashlib
from importlib.metadata import PackageNotFoundError, distribution, version
import json
import math
from pathlib import Path
import platform
import statistics
import subprocess
from urllib.parse import unquote, urlparse

import yaml

from scsim.config_validation import ConfigError, fields, number, validate_seed
from scsim.network_config import UniqueLoader
from scsim.scenario_config import Scenario, load_scenario, run_scenario
from scsim.resilience import measurement_settings
from scsim.environment import SupplyChainEnv, drive_policy


METRICS = (
    "customer_demand_units", "customer_fulfilled_units", "customer_fill_rate_pct",
    "customer_unfulfilled_units", "customer_rejected_disrupted_units", "native_customer_placed_units",
    "native_lost_sales_units",
    "native_disruption_lost_sales_units", "native_backorder_units",
    "native_transportation_cost", "native_revenue", "native_total_cost", "native_profit",
    "sourcing_accepted_actions", "sourcing_denied_actions",
    "external_accepted_actions", "external_denied_actions",
    "approval_submitted", "approval_request_denied", "approval_escalations",
    "approval_pending", "approval_approved", "approval_rejected",
    "approval_execution_denied", "approval_mean_resolved_delay",
    "delegation_granted", "delegation_revoked", "delegation_expired", "delegation_active", "delegation_denied",
    "resilience_on_time_fill_pct", "resilience_matured_demand_units", "resilience_min_bin_fill_pct",
    "resilience_observed_time", "resilience_below_target_time", "resilience_deficit_pp_time",
    "resilience_outage_time", "resilience_target_outage_time", "resilience_recovery_time",
    "resilience_recovery_onset_time",
    "resilience_recovery_confirmed", "resilience_recovery_followup_time", "resilience_transport_order_cost",
    "resilience_transport_during_outage_cost", "resilience_transport_post_outage_cost",
    "resilience_transport_cost_per_fulfilled_unit",
)

# Upper-rounded 97.5% Student t quantiles. For unlisted degrees of freedom,
# use the largest tabulated df <= actual df (slightly conservative).
# This keeps the runner dependency-free; values checked against scipy.stats.t.
T95 = dict(enumerate((
    12.706205, 4.302653, 3.182447, 2.776446, 2.570582, 2.446912,
    2.364625, 2.306005, 2.262158, 2.228139, 2.200986, 2.178813,
    2.160369, 2.144787, 2.131450, 2.119906, 2.109816, 2.100923,
    2.093025, 2.085964, 2.079614, 2.073874, 2.068658, 2.063899,
    2.059539, 2.055530, 2.051831, 2.048408, 2.045230, 2.042273,
), 1))
T95.update({40: 2.021076, 50: 2.008560, 60: 2.000298, 80: 1.990064,
            100: 1.983972, 120: 1.979931, 200: 1.971897, 500: 1.964720,
            1000: 1.962340, 10000: 1.960202})
SUMMARY_FIELDS = ("n", "mean", "stddev", "min", "max", "ci95_low", "ci95_high", "critical_df")


@dataclass(frozen=True)
class Experiment:
    definition: dict
    seeds: tuple
    cases: tuple  # (relative scenario path, loaded Scenario)


@dataclass(frozen=True)
class ExperimentResult:
    runs: list
    summary: list
    pairs: list
    paired_summary: list
    manifest: dict
    schedules: list
    sourcing_audits: list
    resilience_reports: list
    episodes: list


def _seeds(definition):
    if "seeds" in definition:
        if "replications" in definition or "seed_start" in definition:
            raise ConfigError("Specify either seeds or replications/seed_start, not both")
        seeds = definition["seeds"]
        if not isinstance(seeds, list) or not seeds:
            raise ConfigError("seeds: expected nonempty list")
        for seed in seeds:
            validate_seed(seed, "experiment.seeds")
        if len(set(seeds)) != len(seeds):
            raise ConfigError("experiment.seeds: duplicate seed")
        return tuple(seeds)
    count = definition.get("replications")
    if type(count) is not int or count <= 0:
        raise ConfigError("replications: expected positive integer (or specify seeds)")
    start = definition.get("seed_start", 0)
    validate_seed(start, "experiment.seed_start")
    return tuple(range(start, start + count))


def _demand_definition(scenario):
    # Location/label may change; compare the exogenous model of each stable ID.
    return {d["id"]: (d["order_interval"], d["order_quantity"])
            for d in scenario.network["demands"]}


def _validate_cases(definition, cases):
    names = [scenario.definition["name"] for _, scenario in cases]
    if len(names) != len(set(names)):
        raise ConfigError("Experiment scenario names must be unique")
    if definition["baseline"] not in names:
        raise ConfigError("Experiment baseline must name a listed scenario")
    reference = cases[0][1]
    for _, scenario in cases[1:]:
        if scenario.definition["simulation"]["duration"] != reference.definition["simulation"]["duration"]:
            raise ConfigError("Paired experiment requires identical simulation durations")
        if _demand_definition(scenario) != _demand_definition(reference):
            raise ConfigError("Paired experiment requires identical demand IDs and models")


def load_experiment(path):
    """Read a versioned experiment and all scenarios before running anything."""
    path = Path(path)
    try:
        with path.open(encoding="utf-8") as stream:
            definition = yaml.load(stream, Loader=UniqueLoader)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    fields(definition, ("schema_version", "name", "baseline", "scenarios"),
           "experiment", ("seeds", "replications", "seed_start", "require_matched_disruptions", "resilience"))
    if type(definition["schema_version"]) is not int or definition["schema_version"] != 1:
        raise ConfigError("Unsupported experiment schema_version; expected 1")
    for key in ("name", "baseline"):
        if not isinstance(definition[key], str) or not definition[key].strip():
            raise ConfigError(f"experiment.{key}: expected nonempty string")
    if type(definition.get("require_matched_disruptions", False)) is not bool:
        raise ConfigError("require_matched_disruptions: expected boolean")
    paths = definition["scenarios"]
    if not isinstance(paths, list) or len(paths) < 2 or any(
            not isinstance(p, str) or not p.strip() for p in paths):
        raise ConfigError("experiment.scenarios: expected at least two scenario paths")
    seeds = _seeds(definition)
    cases = tuple((p, load_scenario(path.parent / p)) for p in paths)
    _validate_cases(definition, cases)
    if "resilience" in definition and definition["resilience"] is None:
        raise ConfigError("resilience: expected mapping")
    measurement_settings(definition.get("resilience"), cases[0][1].definition["simulation"]["duration"])
    return Experiment(definition, seeds, cases)


def summarize(values):
    """Per-replication mean, sample SD and two-sided nominal 95% t interval."""
    values = [v for v in values if v is not None]
    n = len(values)
    result = dict.fromkeys(SUMMARY_FIELDS)
    result["n"] = n
    if not n:
        return result
    result.update(mean=statistics.mean(values), min=min(values), max=max(values))
    if n < 2:
        return result
    sd = statistics.stdev(values)
    df = max(key for key in T95 if key <= n - 1)
    margin = T95[df] * sd / math.sqrt(n)
    result.update(stddev=sd, ci95_low=result["mean"] - margin,
                  ci95_high=result["mean"] + margin, critical_df=df)
    return result


def summarize_confirmation(values):
    """Wilson score CI for a per-scenario recovery confirmation proportion."""
    values = [v for v in values if v is not None]
    result = summarize(values)
    n = result["n"]
    if n >= 2:
        p = result["mean"]
        z = 1.959963984540054
        denominator = 1 + z * z / n
        center = (p + z * z / (2 * n)) / denominator
        margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
        result.update(ci95_low=max(0, center - margin), ci95_high=min(1, center + margin),
                      critical_df=None)
    return result


def _sha(value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _metrics(result):
    audit = result["sourcing_audit"]
    external = result.get("external_action_audit", [])
    metrics = {
        **result["resilience"]["metrics"],
        "native_customer_placed_units": result["demand_by_customers"][1],
        "native_lost_sales_units": result["lost_sales"][1],
        "native_disruption_lost_sales_units": result["disruption_lost_sales"][1],
        "native_backorder_units": result["backorders"][1],
        "native_transportation_cost": result["transportation_cost"],
        "native_revenue": result["revenue"], "native_total_cost": result["total_cost"],
        "native_profit": result["profit"],
        "sourcing_accepted_actions": sum(row["accepted"] for row in audit),
        "sourcing_denied_actions": sum(not row["accepted"] for row in audit),
        "external_accepted_actions": sum(row["accepted"] for row in external),
        "external_denied_actions": sum(not row["accepted"] for row in external),
    }
    controller = result.get("sourcing_controller")
    approvals = controller.approvals.snapshot() if controller else {}
    for key in ("submitted", "request_denied", "escalations", "pending", "approved", "rejected", "execution_denied", "mean_resolved_delay"):
        metrics[f"approval_{key}"] = approvals.get(key, None if key == "mean_resolved_delay" else 0)
    delegation = controller.delegation.snapshot() if controller and controller.delegation else {}
    for key in ("granted", "revoked", "expired", "active", "denied"):
        metrics[f"delegation_{key}"] = delegation.get(key, 0)
    return {key: metrics[key] for key in METRICS}


def _demand_fingerprint(result):
    # Exogenous arrivals include orders refused by a disrupted retailer.
    final = max(result["scenario_snapshots"].values(), key=lambda snap: snap["time"])
    return _sha({
        "offered": result["resilience"]["demand_fingerprints"],
        "streams": final["random_streams"].get("demand", {}),
    })


def _version(package):
    try:
        return version(package)
    except PackageNotFoundError:
        return None


def _git(root):
    if not (root / ".git").exists():
        return {"revision": None, "dirty": None}
    try:
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                                  check=True, capture_output=True, text=True, timeout=5).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=root,
                               check=True, capture_output=True, text=True, timeout=5).stdout.strip()
        return {"revision": revision, "dirty": bool(dirty)}
    except (OSError, subprocess.SubprocessError):
        return {"revision": None, "dirty": None}


def _backend_source():
    # A package version alone cannot identify an editable fork.
    try:
        raw = distribution("SupplyNetPy").read_text("direct_url.json")
        direct = json.loads(raw) if raw else {}
        editable = bool(direct.get("dir_info", {}).get("editable"))
        location = urlparse(direct.get("url", ""))
        provenance = _git(Path(unquote(location.path))) if editable and location.scheme == "file" else {
            "revision": direct.get("vcs_info", {}).get("commit_id"), "dirty": None}
        return {"editable": editable, **provenance}
    except (PackageNotFoundError, OSError, ValueError):
        return {"editable": None, "revision": None, "dirty": None}


def _manifest(experiment):
    inputs = {}
    for path, scenario in experiment.cases:
        inputs[scenario.definition["name"]] = {
            "path": path, "scenario_sha256": _sha(scenario.definition),
            "network_sha256": _sha(scenario.network),
            "scenario": deepcopy(scenario.definition), "network": deepcopy(scenario.network),
        }
    return {
        "experiment": deepcopy(experiment.definition),
        "experiment_sha256": _sha(experiment.definition),
        "effective_seeds": list(experiment.seeds),
        "scenario_inputs": inputs,
        "python": platform.python_version(),
        "packages": {name: _version(name) for name in (
            "supplychain-env", "SupplyNetPy", "simpy", "networkx", "PyYAML", "numpy", "matplotlib")},
        "source": _git(Path(__file__).resolve().parents[2]),
        "backend_source": _backend_source(),
        "confidence_interval": "Nominal two-sided 95% Student t, conservative tabulated df; "
                               "sample SD, independent replication or paired-difference units; Wilson score for per-scenario recovery confirmation proportion",
        "difference_direction": "scenario minus baseline",
        "fill_rate": "100 * customer units delivered by horizon / offered customer units (including rejected)",
        "demand_fingerprint": "SHA-256 of per-demand offered arrival digests and demand stream digests",
        "disruption_fingerprint": "SHA-256 of canonical effective outage windows",
        "require_matched_disruptions": experiment.definition.get("require_matched_disruptions", False),
        "resilience": measurement_settings(experiment.definition.get("resilience"),
                                            experiment.cases[0][1].definition["simulation"]["duration"]),
        "resilience_recovery": "Confirmation delay from final scheduled outage end; blank if not confirmed; conditional summaries only",
        "resilience_transport": "Order-time link charges and customer delivery dispatch charges; not consolidated financial cost",
        "native_metrics": "SupplyNetPy aggregates; internal transfers and different SKUs may be included",
    }


def run_experiment(experiment, *, policy_factory=None, decision_interval=None,
                   actor="planner", run_scripted_actions=False, policy_id=None):
    """Pair scenarios and seeds; optionally use a fresh external policy per run.

    policy_factory receives the public topology/authority description and
    returns a callable observation -> list of requests. No realized seeds or
    future disruption schedules are passed to that callable.
    """
    _validate_cases(experiment.definition, experiment.cases)
    if policy_factory is not None:
        if not callable(policy_factory):
            raise ConfigError("policy_factory: expected callable")
        number(decision_interval, "decision_interval", True)
        if not isinstance(policy_id, str) or not policy_id.strip():
            raise ConfigError("policy_id: identify the external policy/version")
        execution = {"mode": "external", "actor": actor, "policy_id": policy_id,
                     "decision_interval": decision_interval,
                     "run_scripted_actions": run_scripted_actions}
    else:
        if decision_interval is not None or policy_id is not None:
            raise ConfigError("decision_interval and policy_id require policy_factory")
        execution = {"mode": "scripted"}
    baseline = experiment.definition["baseline"]
    names = [scenario.definition["name"] for _, scenario in experiment.cases]
    runs, pairs, schedules, sourcing_audits, resilience_reports, episodes = [], [], [], [], [], []
    for seed in experiment.seeds:
        block = {}
        for _, scenario in experiment.cases:
            # Explicit per-replication seed overrides the source scenario seed.
            case = deepcopy(scenario.definition)
            case["simulation"]["seed"] = seed
            if policy_factory is None:
                result = run_scenario(Scenario(case, scenario.network), measurement=experiment.definition.get("resilience"))
            else:
                env = SupplyChainEnv(Scenario(case, scenario.network), actor=actor,
                                     measurement=experiment.definition.get("resilience"),
                                     run_scripted_actions=run_scripted_actions)
                env.reset(seed)
                record = drive_policy(env, policy_factory(env.describe()), decision_interval)
                episodes.append(record)
                result = env._completed_result()
            name = case["name"]
            realized = result["scenario_disruptions"]
            fingerprint = _sha(realized["windows"])
            row = {"scenario": name, "seed": seed, "demand_fingerprint": _demand_fingerprint(result),
                   "disruption_fingerprint": fingerprint,
                   "outage_windows": len(realized["windows"]), **_metrics(result)}
            schedules.append({"scenario": name, "seed": seed, "disruption_fingerprint": fingerprint,
                              **realized})
            controller = result.get("sourcing_controller")
            sourcing_audits.append({"scenario": name, "seed": seed, "actions": result["sourcing_audit"],
                                    "final": controller.snapshot() if controller is not None else None,
                                    **({"delegation_audit": controller.delegation.audit} if controller and controller.delegation else {}),
                                    **({"approval_audit": controller.approvals.audit} if controller and
                                       (controller.has_approval_routes or controller.approvals.audit) else {})})
            resilience_reports.append({"scenario": name, "seed": seed, **result["resilience"]})
            block[name] = row
            runs.append(row)
        control = block[baseline]
        for name in names:
            if name == baseline:
                continue
            row = block[name]
            if row["demand_fingerprint"] != control["demand_fingerprint"]:
                raise ConfigError(f"Unmatched customer demand at seed {seed}: {name} vs {baseline}")
            matched_disruptions = row["disruption_fingerprint"] == control["disruption_fingerprint"]
            if experiment.definition.get("require_matched_disruptions", False) and not matched_disruptions:
                raise ConfigError(f"Unmatched disruptions at seed {seed}: {name} vs {baseline}")
            paired = {"scenario": name, "baseline": baseline, "seed": seed,
                      "matched_disruptions": matched_disruptions}
            for key in METRICS:
                paired[key] = (row[key] - control[key]
                               if row[key] is not None and control[key] is not None else None)
            pairs.append(paired)
    summary = [
        {"scenario": name, "metric": key,
         **(summarize_confirmation if key == "resilience_recovery_confirmed" else summarize)(
             [row[key] for row in runs if row["scenario"] == name])}
        for name in names for key in METRICS
    ]
    paired_summary = [
        {"scenario": name, "baseline": baseline, "metric": key,
         **summarize([row[key] for row in pairs if row["scenario"] == name])}
        for name in names if name != baseline for key in METRICS
    ]
    manifest = _manifest(experiment)
    manifest["execution"] = execution
    return ExperimentResult(runs, summary, pairs, paired_summary, manifest, schedules, sourcing_audits, resilience_reports, episodes)


def write_results(result, output_dir):
    """Write a new result directory; never overwrite a previous experiment."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=False)
    tables = {
        "runs.csv": (result.runs, ("scenario", "seed", "demand_fingerprint", "disruption_fingerprint", "outage_windows", *METRICS)),
        "summary.csv": (result.summary, ("scenario", "metric", *SUMMARY_FIELDS)),
        "pairs.csv": (result.pairs, ("scenario", "baseline", "seed", "matched_disruptions", *METRICS)),
        "paired_summary.csv": (result.paired_summary,
                               ("scenario", "baseline", "metric", *SUMMARY_FIELDS)),
    }
    for name, (rows, columns) in tables.items():
        with (output_dir / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
    with (output_dir / "disruptions.jsonl").open("w", encoding="utf-8") as stream:
        for schedule in result.schedules:
            stream.write(json.dumps(schedule, allow_nan=False) + "\n")
    with (output_dir / "sourcing.jsonl").open("w", encoding="utf-8") as stream:
        for audit in result.sourcing_audits:
            stream.write(json.dumps(audit, allow_nan=False) + "\n")
    with (output_dir / "resilience.jsonl").open("w", encoding="utf-8") as stream:
        for report in result.resilience_reports:
            stream.write(json.dumps(report, allow_nan=False) + "\n")
    with (output_dir / "resilience_bins.csv").open("w", encoding="utf-8", newline="") as stream:
        columns = ("scenario", "seed", "start", "end", "offered_units", "delivered_by_horizon_units",
                   "matured_offered_units", "on_time_units", "rejected_at_disrupted_site_units",
                   "on_time_fill_pct", "fully_observable", "full_width", "transport_order_cost")
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for report in result.resilience_reports:
            for row in report["bins"]:
                writer.writerow({"scenario": report["scenario"], "seed": report["seed"], **row})
    if result.episodes:
        with (output_dir / "episodes.jsonl").open("w", encoding="utf-8") as stream:
            for episode in result.episodes:
                stream.write(json.dumps(episode, allow_nan=False) + "\n")
    # Write manifest last, so its presence indicates the CSVs were exported.
    (output_dir / "manifest.json").write_text(
        json.dumps(result.manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return output_dir


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--output", required=True, type=Path,
                        help="New results directory (must not already exist)")
    args = parser.parse_args()
    try:
        if args.output.exists():
            raise ConfigError(f"Output directory already exists: {args.output}")
        result = run_experiment(load_experiment(args.path))
        output = write_results(result, args.output)
    except (ConfigError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps({"experiment": result.manifest["experiment"]["name"],
                      "runs": len(result.runs), "pairs": len(result.pairs),
                      "output": str(output)}, indent=2))


if __name__ == "__main__":
    main()
