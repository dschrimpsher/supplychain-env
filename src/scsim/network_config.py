"""Load version-1 network configurations for SupplyNetPy."""
import argparse
from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path

import simpy
import yaml
import SupplyNetPy.Components as scm

from scsim.config_validation import ConfigError, fields, number, validate_seed
from scsim.distributions import StreamRegistry, validate_distribution


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise ConfigError(f"Invalid or duplicate YAML key: {key!r}")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


INVENTORY_TYPES = ("warehouse", "distributor", "retailer")


def node_sku(node):
    """Explicit SKU carried by a supplier, factory, or typed inventory lane."""
    return node.get("sku", node.get("product", node.get("raw_material")))


def validate(config):
    fields(config, ("schema_version", "simulation", "nodes", "links", "demands"),
           "network", ("materials", "products", "facilities"))
    if type(config["schema_version"]) is not int or config["schema_version"] != 1:
        raise ConfigError("Unsupported schema_version; expected 1")
    fields(config["simulation"], ("duration",), "simulation", ("seed",))
    if "seed" in config["simulation"]:
        validate_seed(config["simulation"]["seed"])
    number(config["simulation"]["duration"], "simulation.duration", True)
    schemas = {
        "materials": "name extraction_quantity extraction_time mining_cost cost",
        "products": "name manufacturing_cost manufacturing_time batch_size bill_of_materials sell_price",
        "links": "source sink cost lead_time",
        "demands": "name demand_node order_interval order_quantity",
    }
    inventory = "capacity initial_level inventory_holding_cost"
    priced = "replenishment product_sell_price"
    node_schemas = {
        "infinite_supplier": "",
        "supplier": f"{inventory} raw_material",
        "factory": f"{inventory} {priced} product",
        "retailer": f"{inventory} {priced} product_buy_price",
        "warehouse": f"{inventory} {priced} product_buy_price",
        "distributor": f"{inventory} {priced} product_buy_price",
    }
    indexes = {}
    for section in ("materials", "products", "nodes", "links", "demands"):
        items = config.get(section, [])
        if not isinstance(items, list):
            raise ConfigError(f"{section}: expected list")
        index = indexes[section] = {}
        for item in items:
            ident = item.get("id") if isinstance(item, dict) else None
            if not isinstance(ident, str) or not ident.strip() or ident in index:
                raise ConfigError(f"{section}: missing, invalid or duplicate id {ident!r}")
            context = f"{section}.{ident}"
            if section == "nodes":
                kind = item.get("node_type")
                if not isinstance(kind, str) or kind not in node_schemas:
                    raise ConfigError(f"{context}: unsupported node_type {kind!r}")
                spec = f"name node_type {node_schemas[kind]}"
            else:
                spec = schemas[section]
            fields(item, ("id", *spec.split()), context,
                   ("sku",) if section == "nodes" and kind in INVENTORY_TYPES else ())
            for key, value in item.items():
                if key in ("id", "name", "node_type", "source", "sink", "raw_material", "product", "demand_node", "sku"):
                    if not isinstance(value, str) or not value.strip():
                        raise ConfigError(f"{context}.{key}: expected nonempty string")
                elif key == "bill_of_materials":
                    if not isinstance(value, dict) or not value:
                        raise ConfigError(f"{context}: expected nonempty bill_of_materials")
                    for material, quantity in value.items():
                        number(quantity, f"{context}.{material}", True)
                elif key == "replenishment":
                    fields(value, ("type", "s", "S"), context)
                    if value["type"] != "ss":
                        raise ConfigError(f"{context}: only ss replenishment supported")
                    number(value["s"], context)
                    number(value["S"], context)
                elif key in ("lead_time", "order_interval", "order_quantity"):
                    validate_distribution(value, f"{context}.{key}")
                else:
                    number(value, f"{context}.{key}", key in (
                        "capacity", "extraction_quantity", "extraction_time",
                        "manufacturing_time", "batch_size", "lead_time",
                        "order_interval", "order_quantity"))
            if "capacity" in item and item["initial_level"] > item["capacity"]:
                raise ConfigError(f"{context}: initial_level exceeds capacity")
            if "replenishment" in item:
                policy = item["replenishment"]
                if not policy["s"] <= policy["S"] <= item["capacity"]:
                    raise ConfigError(f"{context}: require s <= S <= capacity")
            index[ident] = item
    used = set()
    for section in ("nodes", "links", "demands"):
        if not indexes[section]:
            raise ConfigError(f"{section}: at least one required")
        overlap = used.intersection(indexes[section])
        if overlap:
            raise ConfigError(f"Duplicate network id: {sorted(overlap)}")
        used.update(indexes[section])

    def reference(value, section, context):
        if value not in indexes[section]:
            raise ConfigError(f"{context}: unknown {section} reference {value!r}")
    overlap = indexes["materials"].keys() & indexes["products"].keys()
    if overlap:
        raise ConfigError(f"Material and product IDs must be distinct: {sorted(overlap)}")
    dependencies = {}
    for item in indexes["products"].values():
        dependencies[item["id"]] = []
        for material in item["bill_of_materials"]:
            if material in indexes["products"]:
                dependencies[item["id"]].append(material)
            else:
                reference(material, "materials", item["id"])
    try:
        tuple(TopologicalSorter(dependencies).static_order())
    except CycleError as exc:
        raise ConfigError("Cyclic product bill of materials") from exc
    for item in indexes["nodes"].values():
        for key, section in (("raw_material", "materials"), ("product", "products")):
            if key in item:
                reference(item[key], section, item["id"])
    for item in indexes["nodes"].values():
        if "sku" in item and item["sku"] not in indexes["materials"] and item["sku"] not in indexes["products"]:
            raise ConfigError(f"{item['id']}: unknown SKU {item['sku']!r}")
    facilities = config.get("facilities", [])
    if not isinstance(facilities, list):
        raise ConfigError("facilities: expected list")
    grouped = set()
    for facility in facilities:
        fields(facility, ("id", "name", "members"), "facility")
        ident = facility["id"]
        if not isinstance(ident, str) or not ident.strip() or ident in used:
            raise ConfigError(f"invalid or duplicate facility id {ident!r}")
        used.add(ident)
        if not isinstance(facility["name"], str) or not facility["name"].strip():
            raise ConfigError(f"{ident}: facility name must be nonempty")
        members = facility["members"]
        if not isinstance(members, list) or len(members) < 2:
            raise ConfigError(f"{ident}: facility requires at least two SKU lanes")
        skus, kinds = set(), set()
        for member in members:
            if not isinstance(member, str) or member not in indexes["nodes"]:
                raise ConfigError(f"{ident}: unknown facility member {member!r}")
            if member in grouped:
                raise ConfigError(f"{ident}: duplicate facility membership for {member}")
            grouped.add(member)
            lane = indexes["nodes"][member]
            if lane["node_type"] not in INVENTORY_TYPES or "sku" not in lane:
                raise ConfigError(f"{ident}: facility members must be typed inventory lanes")
            if lane["sku"] in skus:
                raise ConfigError(f"{ident}: duplicate SKU {lane['sku']!r}")
            skus.add(lane["sku"])
            kinds.add(lane["node_type"])
        if len(kinds) != 1:
            raise ConfigError(f"{ident}: facility lanes must have the same node type")

    for item in indexes["links"].values():
        for key in ("source", "sink"):
            reference(item[key], "nodes", item["id"])
        if item["source"] == item["sink"]:
            raise ConfigError(f"{item['id']}: self-link unsupported")
        source, sink = (indexes["nodes"][item[key]] for key in ("source", "sink"))
        if "sku" in sink and node_sku(source) != sink["sku"]:
            raise ConfigError(f"{item['id']}: SKU mismatch or untyped source")
        if "sku" in source and sink["node_type"] in INVENTORY_TYPES and "sku" not in sink:
            raise ConfigError(f"{item['id']}: typed inventory requires a typed inventory destination")
    # Each input link must carry a raw material or a manufactured component
    # listed on the receiving factory's BOM.
    incoming = {ident: [] for ident in indexes["nodes"]}
    for link in indexes["links"].values():
        incoming[link["sink"]].append(indexes["nodes"][link["source"]])
    for node in indexes["nodes"].values():
        if node["node_type"] != "factory":
            continue
        suppliers = incoming[node["id"]]
        required = set(indexes["products"][node["product"]]["bill_of_materials"])
        provided = set()
        for supplier in suppliers:
            if supplier["node_type"] == "supplier":
                component = supplier["raw_material"]
            elif supplier["node_type"] == "factory":
                component = supplier["product"]
            elif supplier["node_type"] in ("warehouse", "distributor") and "sku" in supplier:
                component = supplier["sku"]
            else:
                raise ConfigError(f"{node['id']}: factory inputs must be finite suppliers, component factories or typed warehouse/distributor lanes")
            if component not in required:
                raise ConfigError(f"{node['id']}: input {component!r} from {supplier['id']} not in bill of materials")
            provided.add(component)
        if required - provided:
            raise ConfigError(f"{node['id']}: missing raw-material or component suppliers for {sorted(required - provided)}")
    for item in indexes["demands"].values():
        reference(item["demand_node"], "nodes", item["id"])


def load_config(path):
    """Read and validate YAML without constructing backend objects."""
    try:
        with Path(path).open(encoding="utf-8") as stream:
            config = yaml.load(stream, Loader=UniqueLoader)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    validate(config)
    return config


def native(record):
    return {"ID" if key == "id" else key: value for key, value in record.items()}


def constant(value):
    return lambda: value


def build_network(config, *, env=None, node_options=None, link_options=None, seed=None):
    """Create a fresh backend network without changing the input definition.

    Optional trusted Python constructor options are used by the scenario adapter;
    they are not exposed as arbitrary fields in network YAML.
    """
    validate(config)
    config = deepcopy(config)
    effective_seed = config["simulation"].get("seed") if seed is None else seed
    streams = StreamRegistry(effective_seed)
    materials = {item["id"]: scm.RawMaterial(**native(item))
                 for item in config.get("materials", [])}
    products = {item["id"]: item for item in config.get("products", [])}
    intermediate_ids = {key for item in products.values()
                        for key in item["bill_of_materials"] if key in products}
    # A descriptor supplies the unit ID and name expected by native downstream
    # manufacturing. It is not a Supplier and never schedules extraction.
    for key in intermediate_ids:
        item = products[key]
        materials[key] = scm.RawMaterial(
            ID=key, name=item["name"], extraction_quantity=item["batch_size"],
            extraction_time=item["manufacturing_time"],
            mining_cost=item["manufacturing_cost"], cost=item["sell_price"],
        )

    def make_product(product_id):
        # The native Manufacturer mutates its Product's price fields. Each
        # factory needs its own instance while sharing raw-material identities.
        record = native(products[product_id])
        record["raw_materials"] = [(materials[key], quantity) for key, quantity
                                   in record.pop("bill_of_materials").items()]
        return scm.Product(**record)
    nodes = []
    for item in config["nodes"]:
        record = native(item)
        record.pop("sku", None)  # adapter-only metadata
        if "raw_material" in record:
            record["raw_material"] = materials[record["raw_material"]]
        if "product" in record:
            record["product"] = make_product(record["product"])
        if "replenishment" in record:
            policy = record.pop("replenishment")
            record["replenishment_policy"] = scm.SSReplenishment
            record["policy_param"] = {"s": policy["s"], "S": policy["S"]}
        record.update((node_options or {}).get(item["id"], {}))
        nodes.append(record)
    links = []
    for item in config["links"]:
        record = native(item)
        record["lead_time"] = streams.model(record["lead_time"], "link", item["id"], "lead_time")
        record.update((link_options or {}).get(item["id"], {}))
        links.append(record)
    demands = []
    for item in config["demands"]:
        record = native(item)
        record["order_arrival_model"] = streams.model(record.pop("order_interval"), "demand", item["id"], "order_interval")
        record["order_quantity_model"] = streams.model(record.pop("order_quantity"), "demand", item["id"], "order_quantity")
        demands.append(record)
    # In a multi-stage network construct native nodes before creating links,
    # so a producing factory can advertise its output as a downstream input.
    # The descriptor aliases its existing inventory; there is no extra stock,
    # extraction process, or duplicated shipment.
    typed_lanes = {item["id"]: item["sku"] for item in config["nodes"] if "sku" in item}
    if intermediate_ids or typed_lanes:
        env = env if env is not None else simpy.Environment()
        instances = []
        for record in nodes:
            kind = record["node_type"]
            if kind == "factory":
                instance = scm.Manufacturer(env=env, **{
                    key: value for key, value in record.items() if key != "node_type"
                })
                if instance.product.ID in intermediate_ids:
                    instance.raw_material = materials[instance.product.ID]
            elif kind in ("supplier", "infinite_supplier"):
                instance = scm.Supplier(env=env, **record)
            else:
                instance = scm.InventoryNode(env=env, **record)
                sku = typed_lanes.get(record["ID"])
                # A stored component (or raw material) advertises its actual
                # inventory to downstream factories using the same descriptor.
                if sku in materials:
                    instance.raw_material = materials[sku]
            instances.append(instance)
        nodes = instances
    # List order is intentional: native factory sourcing depends on link order.
    network = scm.create_sc_net(nodes=nodes, links=links, demands=demands, env=env)
    streams.arm()
    network["random_seed"] = effective_seed
    network["random_streams"] = streams
    network["node_skus"] = {item["id"]: node_sku(item) for item in config["nodes"]}
    network["facilities"] = {
        item["id"]: {"name": item["name"],
                     "members": {typed_lanes[member]: member for member in item["members"]}}
        for item in config.get("facilities", [])
    }
    network["num_of_facilities"] = (len(nodes)
        - sum(len(item["members"]) for item in config.get("facilities", []))
        + len(network["facilities"]))
    return network


def run_config(config, *, logging=False, seed=None):
    """Run a fresh network for the configured horizon; return native results."""
    return scm.simulate_sc_net(build_network(config, seed=seed),
                               sim_time=config["simulation"]["duration"], logging=logging)


SUMMARY_KEYS = (
    "num_of_nodes", "num_of_links", "demand_by_customers",
    "fulfillment_received_by_customers", "lost_sales", "backorders",
    "available_inv", "revenue", "total_cost", "profit",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    try:
        network = run_config(load_config(args.path), logging=args.trace)
    except (ConfigError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps({key: network[key] for key in (*SUMMARY_KEYS, "num_of_facilities", "random_seed")}, indent=2,
                     default=lambda value: value.item()))


if __name__ == "__main__":
    main()
