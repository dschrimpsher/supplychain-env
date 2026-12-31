"""Deterministic outages on the alternative-sourcing reference network.

Native SupplyNetPy outages prevent new orders, not ongoing shipments,
mining or manufacturing. No inventory destruction or random failures.
"""
import argparse
import json

import SupplyNetPy.Components as scm

from scsim.experiments.alternative_sourcing import build_network, supplier_orders


OUTAGE_START = 12
OUTAGE_DURATION = 20
RECOVERY = OUTAGE_START + OUTAGE_DURATION
HORIZON = RECOVERY + OUTAGE_START  # stop before the next scheduled disruption
SCENARIOS = {
    "control": ((), ()),
    "supplier_failure": (("A1",), ()),
    "link_failure": ((), ("LA1",)),
    "both_suppliers": (("A1", "A2"), ()),
}


def snapshot(network):
    """Copy scalar counters and statuses; never retain mutable stats lists."""
    factory = network["nodes"]["F1"]
    return {
        "time": network["env"].now,
        "supplier_orders": {
            site: list(counts) for site, counts in supplier_orders(network).items()
        },
        "customer_demand": list(network["demand_by_customers"]),
        "customer_fulfillment": list(network["fulfillment_received_by_customers"]),
        "lost_sales": list(network["lost_sales"]),
        "factory_blocked": list(factory.stats.blocked),
        "production": factory.stats.total_products_manufactured,
        "factory_inventory": factory.inventory.level,
        "retailer_inventory": network["nodes"]["R1"].inventory.level,
        "node_status": {
            site: network["nodes"][site].node_status for site in ("A1", "A2")
        },
        "link_status": network["links"]["LA1"].status,
    }


def run_sim(scenario="control", logging=False):
    failed_nodes, failed_links = SCENARIOS[scenario]
    network = build_network(
        node_overrides={
            site: {"node_disrupt_time": OUTAGE_START,
                   "node_recovery_time": OUTAGE_DURATION}
            for site in failed_nodes
        },
        link_overrides={
            link: {"link_disrupt_time": OUTAGE_START,
                   "link_recovery_time": OUTAGE_DURATION}
            for link in failed_links
        },
    )
    phases = {}
    # simulate_sc_net advances to, but excludes events at, the given time.
    # Thus both boundary snapshots are before the respective state changes.
    for phase, time in (
        ("before", OUTAGE_START),
        ("during", RECOVERY),
        ("after", HORIZON),
    ):
        scm.simulate_sc_net(network, sim_time=time, logging=logging)
        phases[phase] = snapshot(network)
    network["phase_snapshots"] = phases
    return network


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", nargs="?", choices=SCENARIOS)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    if args.trace and args.scenario is None:
        parser.error("--trace requires a single scenario")
    results = {}
    for scenario in (args.scenario,) if args.scenario else SCENARIOS:
        network = run_sim(scenario, logging=args.trace)
        results[scenario] = network["phase_snapshots"]
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
