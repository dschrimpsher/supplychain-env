# Supply Chain Environment

A headless, configurable supply chain simulation testbed for reproducible research. The environment is independent of learning algorithms, governance policies and optimization solvers.

## Quick start

Requires Python 3.11 or newer (3.12.3 verified on Linux with SupplyNetPy 0.5.1 and pytest 9.2.0).

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev]'
python -m scsim
pytest
```

## Configuration-driven networks

Run a synthetic network without editing Python:

```bash
python -m scsim.network_config configs/basic_inventory.yaml
python -m scsim.network_config configs/manufacturing.yaml
python -m scsim.network_config configs/alternative_sourcing.yaml
```

Add `--trace` to enable native logging. The CLI emits selected summary metrics as JSON.

```python
from scsim.network_config import load_config, build_network, run_config

config = load_config("configs/manufacturing.yaml")
network = build_network(config)  # Fresh, unrun SupplyNetPy network
result = run_config(config)      # Builds and runs a separate fresh network
print(result["fulfillment_received_by_customers"])
```

Schema version 1 uses the following sections:

- `simulation.duration`: positive simulation horizon (days in the examples).
- `materials`: raw material IDs, extraction quantities/times, mining costs and prices.
- `products`: manufacturing cost/time, batch size, sale price, and `bill_of_materials` mapping raw-material or intermediate-product IDs to required quantities per finished unit. Material/product IDs share one namespace; cyclic BOMs are rejected.
- `nodes`: ordered descriptions of finite suppliers, infinite suppliers, factories, warehouses, distributors and retailers. Inventory sites specify capacity, initial inventory, costs and, where applicable, native `ss` replenishment thresholds.
- `links`: ordered directed connections, cost per shipment/order and constant lead time. **Link order matters** for native factory sourcing.
- `demands`: customer streams with target node, constant interarrival time and order quantity.

See the [example configurations](configs/) for exact field names and supported settings. IDs must be unique across nodes, links and demand streams; material and product IDs are unique within their own sections. All time quantities must use the same unit. The current loader supports deterministic inputs only; empirical inputs, multiple stocked products per site, stochastic distributions and external decisions remain future work. The existing Python experiments remain independent regression controls.

## Configuration-driven scenarios

Network YAML describes infrastructure and baseline operating parameters. Scenario YAML references a network and defines the conditions for a particular experiment, independently of governance or decision policies.

```yaml
schema_version: 1
name: both_suppliers
network: ../alternative_sourcing.yaml  # Relative to this scenario file
simulation: {duration: 44, seed: 42}
checkpoints: {before: 12, during: 32, after: 44}
disruptions:
  - {target_type: node, target: A1, start: 12, duration: 20}
  - {target_type: node, target: A2, start: 12, duration: 20}
```

```bash
python -m scsim.scenario_config configs/scenarios/both_suppliers.yaml
python -m scsim.scenario_config configs/scenarios/control.yaml
```

```python
from scsim.scenario_config import load_scenario, build_scenario, run_scenario

scenario = load_scenario("configs/scenarios/both_suppliers.yaml")
network = build_scenario(scenario)  # fresh and not yet run
result = run_scenario(scenario)     # fresh run, independent of network above
print(result["scenario_snapshots"]["after"]["summary"])
```

Version 1 scenario rules:

- `simulation.duration` overrides the network's default run horizon. Optional integer `seed` is recorded as metadata only; the current inputs are entirely deterministic. No seeded stochastic streams are implemented yet.
- `disruptions` is optional (empty for a control). Each entry names a node or link and a positive absolute start time and duration, ending no later than the horizon. Multiple windows per target are supported, but must be separated by a positive gap. Native SupplyNetPy outages block new orders, not ongoing shipments, mining or production. No stock destruction or capacity changes are enabled.
- `checkpoints` optionally maps names to distinct positive times within the horizon. Observations are immediately **before** events at the specified time, including a recovery at the horizon itself. If no checkpoint names the horizon, a `final` snapshot is added automatically.
- Snapshots copy summary counters, node status/inventory/orders/production (where available), disruption counters for nodes and links, per-link order/receipt/backorder counts, per-demand stream order/fulfillment counts, and factories' input stocks and in-process flags; they are not a complete event history or final research observation API. Missing/non-finite inventory is represented as null.
- The schedule adapter uses the backend's native disruption and recovery processes rather than modifying the fork. Outages occur once per listed window, not periodically. The CLI emits JSON; with `--trace`, native logging reopens its trace file at each checkpoint, so capture stdout/stderr for the full run.

The four original fixtures in [configs/scenarios/](configs/scenarios/) reproduce the existing disruption controls; three reference-network fixtures exercise a larger topology. Keep topology and scenario files separate so the same scenario can subsequently be replayed across different governance policies. Empirical data adapters, random disruptions, demand/capacity shocks and governance remain separate future work.

## Interconnected reference network

[reference_network.yaml](configs/reference_network.yaml) defines 13 operational sites: three finite raw-material suppliers, three factories, three warehouses and four retailers, connected by 23 directed transport links and serving four demand streams. All factories make the same finished SKU using two raw materials; A has alternative sources but B is a common dependency. Every factory, warehouse and retailer has more than one inbound link. The synthetic capacities, costs and lead times are illustrative, not empirical estimates.

```bash
python -m scsim.network_config configs/reference_network.yaml
python -m scsim.scenario_config configs/scenarios/reference_control.yaml
python -m scsim.scenario_config configs/scenarios/reference_warehouse_failure.yaml
python -m scsim.scenario_config configs/scenarios/reference_shared_material_failure.yaml
```

| Scenario (60 days) | Customer units fulfilled / demanded | Lost units |
|---|---:|---:|
| Control | 1200 / 1200 | 0 |
| W1 outage, days 20–40 | 1200 / 1200 | 0 |
| B1 outage, days 20–50 | 1034 / 1200 | 166 |

During W1's outage, R1 and R4 redirect orders to W2 (100 and 120 units, respectively) and return to W1 after recovery. During the shared-material outage, stock buffers initially protect customer service, but losses emerge before B1 recovers and continue afterward. These results characterize the pinned backend with the specified deterministic inputs; do not interpret them as general empirical resilience findings.

Warehouses/distributors use the native inventory-node class and default supplier selection. Link ordering sets primary and fallback routes; no optimization or governance is implied. A factory must have finite raw-material suppliers or component-producing factories covering its bill of materials. Direct manufacturing stages are supported through the adapter below. Inventory sites in the reference network hold the same single finished product, not separate SKU balances. Multiple instances of the same product definition are constructed independently per factory to avoid shared mutable price fields.

## Multi-stage manufacturing and reserve component sources

[multistage_manufacturing.yaml](configs/multistage_manufacturing.yaml) adds three manufacturing stages, two raw-material suppliers, four factories (two alternative component factories), eight links and one retailer. Finished outputs are direct inputs to the next factory; products can be listed in any configuration order:

```yaml
# Bills of materials, expressed as quantities per finished unit:
# C1: {A: 2}
# C2: {C1: 2, B: 1}
# P1: {C2: 1, B: 1}
```

The backend requires raw-material descriptors for manufacturing inputs. The adapter creates a descriptor for each intermediate product and makes the component-producing factory advertise it on its existing native node before linking. No additional supplier, extraction process, inventory or shipment is created; the actual upstream factory stock is consumed and its native inventory and manufacturing processes replenish it. The descriptor's price is nominal; transaction costs use the native source's sell price. The adapter rejects cyclic BOMs, ambiguous IDs, missing inputs and links carrying items not needed by the receiving factory.

```bash
python -m scsim.network_config configs/multistage_manufacturing.yaml
python -m scsim.scenario_config configs/scenarios/multistage_control.yaml
python -m scsim.scenario_config configs/scenarios/multistage_component_failure.yaml
```

In the 60-day synthetic control, all 300 customer units are served, and reserve factory F2 has no downstream orders or production. In the 20-day F1 outage, F2 supplies 240 components, produces 480 units in total (including replenishment of its own stock), and F3 returns to F1 after recovery. All 300 customer units are still fulfilled. Tests reconcile finished-stock flows and downstream BOM consumption, including goods in transit at the selected cutoff.

This supports direct factory-to-factory flows for acyclic multi-stage BOMs, with one output SKU per factory. Intermediate-product warehousing and multi-SKU stocking, comprehensive work-in-progress/economic accounting, and dynamic supplier qualification or topology changes are not implemented. A pre-existing, eligible alternate supplier is not the same as an unqualified supplier that is activated by a governance decision; the latter belongs in the future action interface. Native non-destructive disruptions continue already accepted shipments and production.

See [PROJECT_NOTES.md](PROJECT_NOTES.md) for the roadmap.
