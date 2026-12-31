"""Characterize native factory sourcing in SupplyNetPy 0.5.1.

All scenarios use the same bill of materials and demand. A1 and A2
share one RawMaterial definition; costs that vary by route are transport
costs per order, not the material's common per-unit purchase price.
"""
import SupplyNetPy.Components as scm


SCENARIOS = {
    "a1_first": (False, False),
    "a2_first": (True, False),
    "cost_reversed": (False, True),
}


def build_network(scenario="a1_first", *, node_overrides=None, link_overrides=None):
    """Build a fresh network; optional per-ID settings support experiments."""
    reverse_links, reverse_costs = SCENARIOS[scenario]

    material_a = scm.RawMaterial(
        ID="A", name="Material A", extraction_quantity=100,
        extraction_time=1, mining_cost=1, cost=2,
    )
    material_b = scm.RawMaterial(
        ID="B", name="Material B", extraction_quantity=100,
        extraction_time=1, mining_cost=1, cost=3,
    )
    suppliers = [
        {
            "ID": supplier_id,
            "name": supplier_id,
            "node_type": "supplier",
            "capacity": 1000,
            "initial_level": 1000,
            "inventory_holding_cost": 0.01,
            "raw_material": material,
        }
        for supplier_id, material in (
            ("A1", material_a), ("A2", material_a), ("B1", material_b)
        )
    ]
    product = scm.Product(
        ID="P1", name="Finished product", manufacturing_cost=5,
        manufacturing_time=1, batch_size=10,
        raw_materials=[(material_a, 2), (material_b, 1)],
        sell_price=20,
    )
    factory = {
        "ID": "F1", "name": "Factory", "node_type": "factory",
        "capacity": 60, "initial_level": 40,
        "inventory_holding_cost": 0.02,
        "replenishment_policy": scm.SSReplenishment,
        "policy_param": {"s": 40, "S": 60},
        "product": product, "product_sell_price": 20,
    }
    retailer = {
        "ID": "R1", "name": "Retailer", "node_type": "retailer",
        "capacity": 40, "initial_level": 40,
        "inventory_holding_cost": 0.2,
        "replenishment_policy": scm.SSReplenishment,
        "policy_param": {"s": 20, "S": 40},
        "product_buy_price": 20, "product_sell_price": 30,
    }
    cost_a1, cost_a2 = (15, 5) if reverse_costs else (5, 15)
    a_links = [
        {"ID": "LA1", "source": "A1", "sink": "F1",
         "cost": cost_a1, "lead_time": lambda: 4},
        {"ID": "LA2", "source": "A2", "sink": "F1",
         "cost": cost_a2, "lead_time": lambda: 1},
    ]
    if reverse_links:
        a_links.reverse()
    links = [
        *a_links,
        {"ID": "LB1", "source": "B1", "sink": "F1", "cost": 5,
         "lead_time": lambda: 2},
        {"ID": "LFR", "source": "F1", "sink": "R1", "cost": 5,
         "lead_time": lambda: 2},
    ]
    demand = {
        "ID": "D1", "name": "Customers", "demand_node": "R1",
        "order_arrival_model": lambda: 1,
        "order_quantity_model": lambda: 5,
    }
    nodes = [*suppliers, factory, retailer]
    for descriptions, overrides in ((nodes, node_overrides), (links, link_overrides)):
        if overrides:
            by_id = {item["ID"]: item for item in descriptions}
            for item_id, settings in overrides.items():
                by_id[item_id].update(settings)
    return scm.create_sc_net(
        nodes=nodes,
        links=links,
        demands=[demand],
    )


def run_sim(scenario="a1_first", logging=False):
    network = build_network(scenario)
    return scm.simulate_sc_net(network, sim_time=20, logging=logging)


def supplier_orders(network):
    """Return [orders received, units requested] for each raw supplier."""
    return {
        site: network["nodes"][site].stats.get_statistics()["demand_received"]
        for site in ("A1", "A2", "B1")
    }


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", nargs="?", choices=SCENARIOS)
    parser.add_argument("--trace", action="store_true",
                        help="Enable SupplyNetPy logging for one scenario")
    args = parser.parse_args()
    if args.trace and args.scenario is None:
        parser.error("--trace requires a single scenario")
    for scenario in (args.scenario,) if args.scenario else SCENARIOS:
        network = run_sim(scenario, logging=args.trace)
        print(f"Scenario: {scenario}")
        print(f"Supplier orders: {supplier_orders(network)}")
        print(f"Customer demand: {network['demand_by_customers']}")
        print(f"Customer fulfillment: {network['fulfillment_received_by_customers']}")
        print(f"Transport cost: {network['transportation_cost']}")
        print()


if __name__ == "__main__":
    main()
