"""Versioned experimental scenarios over a reusable network definition."""
import argparse
from bisect import bisect_right
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

import simpy
import yaml
import SupplyNetPy.Components as scm

from scsim.disruption_models import realize, schedule_map, validate_models
from scsim.visibility import validate_visibility
from scsim.sourcing import SourcingController, validate_sourcing
from scsim.resilience import CustomerLedger, make_report, measurement_settings
from scsim.operations import validate_operations
from scsim.network_config import (
    ConfigError, SUMMARY_KEYS, UniqueLoader, build_network, fields,
    load_config, number, validate, validate_seed,
)


@dataclass(frozen=True)
class Scenario:
    """Loaded scenario and its referenced network data (no live objects)."""

    definition: dict
    network: dict


def _validate(definition, network):
    fields(definition, ("schema_version", "name", "network", "simulation"),
           "scenario", ("disruptions", "checkpoints", "disruption_models", "sourcing", "operations", "visibility"))
    if type(definition["schema_version"]) is not int or definition["schema_version"] != 1:
        raise ConfigError("Unsupported scenario schema_version; expected 1")
    for key in ("name", "network"):
        if not isinstance(definition[key], str) or not definition[key].strip():
            raise ConfigError(f"scenario.{key}: expected nonempty string")
    simulation = definition["simulation"]
    fields(simulation, ("duration",), "scenario.simulation", ("seed",))
    horizon = simulation["duration"]
    number(horizon, "scenario.simulation.duration", True)
    if "seed" in simulation:
        validate_seed(simulation["seed"], "scenario.simulation.seed")

    validate(network)
    targets = {kind: {item["id"] for item in network[kind + "s"]}
               for kind in ("node", "link")}
    facilities = {item["id"]: item["members"] for item in network.get("facilities", [])}
    targets["facility"] = set(facilities)
    disruptions = definition.get("disruptions", [])
    if not isinstance(disruptions, list):
        raise ConfigError("disruptions: expected list")
    schedules = defaultdict(list)
    for event in disruptions:
        fields(event, ("target_type", "target", "start", "duration"), "disruption")
        kind, target = event["target_type"], event["target"]
        if not isinstance(kind, str) or kind not in targets:
            raise ConfigError("disruption.target_type: expected node or link or facility")
        if not isinstance(target, str) or target not in targets[kind]:
            raise ConfigError(f"disruption: unknown {kind} target {target!r}")
        start, duration = event["start"], event["duration"]
        number(start, "disruption.start", True)
        number(duration, "disruption.duration", True)
        if not start < horizon or not start < start + duration <= horizon:
            raise ConfigError("disruption: window must be within the simulation horizon")
        if kind == "facility":
            for member in facilities[target]:
                schedules["node", member].append((start, duration))
        else:
            schedules[kind, target].append((start, duration))
    for target, windows in schedules.items():
        windows.sort()
        for (start, duration), (next_start, _) in zip(windows, windows[1:]):
            if start + duration >= next_start:
                raise ConfigError(f"disruption: overlapping or touching windows for {target}")

    validate_models(definition.get("disruption_models", []), targets, facilities)
    if "sourcing" in definition:
        validate_sourcing(definition["sourcing"], targets["link"], horizon)
    if "operations" in definition:
        validate_operations(definition["operations"], network)

    if "visibility" in definition:
        validate_visibility(definition["visibility"], network, definition.get("sourcing", {}))

    checkpoints = definition.get("checkpoints", {})
    if not isinstance(checkpoints, dict):
        raise ConfigError("checkpoints: expected mapping of names to times")
    used_times = set()
    for name, at in checkpoints.items():
        if not isinstance(name, str) or not name.strip():
            raise ConfigError("checkpoint: expected nonempty name")
        number(at, f"checkpoint.{name}", True)
        if at > horizon or at in used_times or (name == "final" and at != horizon):
            raise ConfigError(f"checkpoint.{name}: invalid or duplicate time")
        used_times.add(at)
    return schedules


def validate_scenario(scenario):
    """Validate an in-memory scenario without generating events or creating a network."""
    _validate(scenario.definition, scenario.network)


def load_scenario(path):
    """Read a scenario and its network, resolving paths relative to the scenario."""
    path = Path(path)
    try:
        with path.open(encoding="utf-8") as stream:
            definition = yaml.load(stream, Loader=UniqueLoader)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(definition, dict) or not isinstance(definition.get("network"), str):
        raise ConfigError("scenario.network: expected path")
    network = load_config(path.parent / definition["network"])
    _validate(definition, network)
    return Scenario(definition, network)


def _timing(env, windows):
    """Adapt absolute windows to native repeatable wait/recovery callables.

    SupplyNetPy probes both callables during construction. The delay function
    therefore uses the simulation clock rather than consuming a list on calls.
    Infinity parks the native process once all requested windows are exhausted.
    """
    starts = [start for start, _ in windows]
    current = 0

    def delay():
        nonlocal current
        current = bisect_right(starts, env.now)
        if current == len(windows):
            return float("inf")
        return starts[current] - env.now

    def recovery():
        return windows[min(current, len(windows) - 1)][1]

    return delay, recovery


def realize_disruptions(scenario):
    """Resolve all outages independently of the simulator and decision policy."""
    _validate(scenario.definition, scenario.network)
    definition = scenario.definition
    facilities = {item["id"]: item["members"] for item in scenario.network.get("facilities", [])}
    seed = definition["simulation"].get("seed", scenario.network["simulation"].get("seed"))
    return realize(definition.get("disruption_models", []), definition.get("disruptions", []),
                   facilities, definition["simulation"]["duration"], seed)


def materialize_scenario(scenario):
    """Return a scenario with only explicit native target outages for replay."""
    realized = realize_disruptions(scenario)
    definition = deepcopy(scenario.definition)
    definition.pop("disruption_models", None)
    definition["disruptions"] = realized["windows"]
    return Scenario(definition, deepcopy(scenario.network))


def build_scenario(scenario):
    """Construct a fresh native network with pre-realized non-destructive outages."""
    realized = realize_disruptions(scenario)
    schedules = schedule_map(realized["windows"])
    env = simpy.Environment()
    options = {"node": {}, "link": {}}
    for (kind, target), windows in schedules.items():
        delay, recovery = _timing(env, windows)
        options[kind][target] = {
            f"{kind}_disrupt_time": delay,
            f"{kind}_recovery_time": recovery,
        }
    for site in scenario.definition.get("operations", {}).get("manual_nodes", []):
        options["node"].setdefault(site, {})["replenishment_policy"] = None
    network = build_network(scenario.network, env=env,
                         node_options=options["node"], link_options=options["link"],
                         seed=scenario.definition["simulation"].get("seed"))
    network["scenario_disruptions"] = realized
    network["customer_ledger"] = CustomerLedger(network)
    if "sourcing" in scenario.definition:
        configuration = scenario.definition["sourcing"]
        controller = SourcingController(network, configuration, scenario.definition["simulation"]["duration"])
        network["sourcing_controller"] = controller
        controller.schedule(configuration.get("actions", []), configuration.get("delegation", {}).get("events", []))
    return network


def snapshot(network, *, include_summary=True, include_random_streams=True):
    """Copy generic cumulative metrics and per-site/link disruption counters."""
    nodes = {}
    for key, node in network["nodes"].items():
        stats = getattr(node, "stats", None)
        inventory = getattr(getattr(node, "inventory", None), "level", None)
        if inventory == float("inf"):
            inventory = None
        queued = sum(link.stats.backorder[1] for link in node.suppliers)
        dropped = getattr(stats, "dropped_qty", 0)
        outstanding = stats.demand_placed[1] - stats.fulfillment_received[1] - dropped
        # Manufacturers have unlike input units; pipeline balances below are
        # only meaningful for single-SKU inventory lanes.
        is_lane = node.node_type in ("warehouse", "distributor", "retailer", "store", "shop")
        nodes[key] = {
            "sku": network.get("node_skus", {}).get(key),
            "status": node.node_status,
            "capacity": (node.inventory.capacity if node.inventory.capacity != float("inf") else None),
            "inventory_position": node.position() if inventory is not None else None,
            "pending_orders": getattr(node, "pending_orders", None),
            "inbound_queued_units": queued if is_lane else None,
            "inbound_outstanding_units": outstanding if is_lane else None,
            "inbound_in_transit_units": outstanding - queued if is_lane else None,
            "dropped_units": dropped,
            "inventory": inventory,
            "orders_received": getattr(stats, "demand_received", None),
            "production": getattr(stats, "total_products_manufactured", None),
            "raw_inventory": getattr(node, "raw_inventory_counts", None),
            "production_in_progress": getattr(node, "production_cycle", None),
            "blocked": getattr(stats, "blocked", None),
            "disruptions": getattr(stats, "disruptions", None),
            "disrupted_time": getattr(stats, "disrupted_time", None),
        }
    links = {
        key: {"status": link.status, "disruptions": link.stats.disruptions,
              "disrupted_time": link.stats.disrupted_time,
              "orders_placed": link.stats.demand_placed,
              "fulfillment_received": link.stats.fulfillment_received,
              "backorders": link.stats.backorder}
        for key, link in network["links"].items()
    }
    demands = {
        key: {"demand_placed": demand.stats.demand_placed,
              "fulfillment_received": demand.stats.fulfillment_received}
        for key, demand in network["demands"].items()
    }
    facilities = {}
    for key, facility in network.get("facilities", {}).items():
        lanes = {sku: nodes[member] for sku, member in facility["members"].items()}
        statuses = {lane["status"] for lane in lanes.values()}
        facilities[key] = {
            "name": facility["name"],
            "status": next(iter(statuses)) if len(statuses) == 1 else "partial",
            "inventory_by_sku": lanes,
        }
    sourcing = network.get("sourcing_controller")
    return deepcopy({
        **({"sourcing": sourcing.snapshot()} if sourcing is not None else {}),
        "time": network["env"].now,
        "num_of_facilities": network.get("num_of_facilities", network["num_of_nodes"]),
        "facilities": facilities,
        **({"random_streams": network["random_streams"].statistics()} if include_random_streams else {}),
        **({"summary": {key: network[key] for key in SUMMARY_KEYS}} if include_summary else {}),
        "nodes": nodes,
        "links": links,
        "demands": demands,
    })


def run_scenario(scenario, *, logging=False, measurement=None):
    """Run to the named checkpoints and horizon; return native results + snapshots."""
    definition = scenario.definition
    horizon = definition["simulation"]["duration"]
    settings = measurement_settings(measurement, horizon)
    network = build_scenario(scenario)
    checkpoints = dict(definition.get("checkpoints", {}))
    if horizon not in checkpoints.values():
        checkpoints["final"] = horizon
    snapshots = {}
    for name, at in sorted(checkpoints.items(), key=lambda pair: pair[1]):
        scm.simulate_sc_net(network, sim_time=at, logging=logging)
        snapshots[name] = snapshot(network)
    network["scenario_name"] = definition["name"]
    network["scenario_seed"] = network["random_seed"]
    network["scenario_snapshots"] = snapshots
    controller = network.get("sourcing_controller")
    network["sourcing_audit"] = controller.audit if controller is not None else []
    network["resilience"] = make_report(network, horizon, settings)
    return network


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--realize-only", action="store_true", help="Print explicit replay scenario as JSON")
    args = parser.parse_args()
    try:
        scenario = load_scenario(args.path)
        if args.realize_only:
            replay = materialize_scenario(scenario).definition
            replay["network"] = str((args.path.parent / replay["network"]).resolve())
            print(json.dumps(replay, indent=2, allow_nan=False))
            return
        result = run_scenario(scenario, logging=args.trace)
    except (ConfigError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps({
        "name": result["scenario_name"],
        "seed": result["scenario_seed"],
        "disruptions": result["scenario_disruptions"],
        "sourcing_audit": result["sourcing_audit"],
        **({"delegation_audit": result["sourcing_controller"].delegation.audit}
           if result.get("sourcing_controller") and result["sourcing_controller"].delegation is not None else {}),
        **({"approval_audit": result["sourcing_controller"].approvals.audit}
           if result.get("sourcing_controller") and
           (result["sourcing_controller"].has_approval_routes or result["sourcing_controller"].approvals.audit) else {}),
        "resilience": result["resilience"],
        "checkpoints": result["scenario_snapshots"],
    }, indent=2, allow_nan=False, default=lambda value: value.item()))


if __name__ == "__main__":
    main()
