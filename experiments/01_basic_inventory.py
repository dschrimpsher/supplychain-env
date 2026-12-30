from importlib import import_module
from importlib.metadata import version
import SupplyNetPy.Components as scm

def main():
    import_module("SupplyNetPy")
    print(f"SupplyNetPy {version('supplynetpy')} imported successfully.")

    supplier = {
        "ID": "S1",
        "name": "Supplier",
        "node_type": "infinite_supplier",
    }

    retailer = {
        "ID": "R1",
        "name": "Retailer",
        "node_type": "retailer",
        "capacity": 150,
        "initial_level": 50,
        "inventory_holding_cost": 0.2,
        "replenishment_policy": scm.SSReplenishment,
        "policy_param": {"s": 100, "S": 150},
        "product_buy_price": 100,
        "product_sell_price": 105,
    }

    link = {
        "ID": "L1",
        "source": "S1",
        "sink": "R1",
        "cost": 5,
        "lead_time": lambda: 2,
    }

    demand = {
        "ID": "D1",
        "name": "Customers",
        "order_arrival_model": lambda: 1,
        "order_quantity_model": lambda: 10,
        "demand_node": "R1",
    }

    network = scm.create_sc_net(
        nodes=[supplier, retailer],
        links=[link],
        demands=[demand],
    )

    network = scm.simulate_sc_net(
        network,
        sim_time=20,
        logging=True,
    )





if __name__ == "__main__":
    main()
