"""Deterministic two-material manufacturing experiment."""
import SupplyNetPy.Components as scm


def run_sim(logging=False):
    materials = [
        scm.RawMaterial(ID="A", name="Material A", extraction_quantity=100,
                        extraction_time=1, mining_cost=1, cost=2),
        scm.RawMaterial(ID="B", name="Material B", extraction_quantity=100,
                        extraction_time=1, mining_cost=1, cost=3),
    ]
    suppliers = [
        {"ID": f"S{i}", "name": f"Supplier {i}", "node_type": "supplier",
         "capacity": 1000, "initial_level": 1000,
         "inventory_holding_cost": 0.01, "raw_material": material}
        for i, material in enumerate(materials, 1)
    ]
    product = scm.Product(
        ID="P1", name="Finished product", manufacturing_cost=5,
        manufacturing_time=1, batch_size=10,
        raw_materials=[(materials[0], 2), (materials[1], 1)],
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
    links = [
        {"ID": "L1", "source": "S1", "sink": "F1", "cost": 5,
         "lead_time": lambda: 2},
        {"ID": "L2", "source": "S2", "sink": "F1", "cost": 5,
         "lead_time": lambda: 2},
        {"ID": "L3", "source": "F1", "sink": "R1", "cost": 5,
         "lead_time": lambda: 2},
    ]
    demand = {
        "ID": "D1", "name": "Customers", "demand_node": "R1",
        "order_arrival_model": lambda: 1,
        "order_quantity_model": lambda: 5,
    }
    network = scm.create_sc_net(
        nodes=[*suppliers, factory, retailer], links=links, demands=[demand]
    )
    return scm.simulate_sc_net(network, sim_time=20, logging=logging)


if __name__ == "__main__":
    run_sim(logging=True)
