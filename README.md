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

- `simulation.duration`: positive simulation horizon (days in the examples); optional `simulation.seed` is the default random seed.
- `materials`: raw material IDs, extraction quantities/times, mining costs and prices.
- `products`: manufacturing cost/time, batch size, sale price, and `bill_of_materials` mapping raw-material or intermediate-product IDs to required quantities per finished unit. Material/product IDs share one namespace; cyclic BOMs are rejected.
- `nodes`: ordered descriptions of finite suppliers, infinite suppliers, factories, warehouses, distributors and retailers. Inventory sites specify capacity, initial inventory, costs and, where applicable, native `ss` replenishment thresholds.
- `links`: ordered directed connections, cost per shipment/order and scalar or distributed lead time. **Link order matters** for native factory sourcing.
- `demands`: customer streams with target node, scalar or distributed interarrival time and order quantity.

See the [example configurations](configs/) for exact field names and supported settings. IDs must be unique across nodes, links and demand streams; material and product IDs are unique within their own sections. All time quantities must use the same unit. The current loader supports deterministic and stochastic demand/transport inputs; empirical dataset ingestion, stochastic production and disruptions, pooled capacity across SKUs, multiple outputs per production line and external decisions remain future work. The existing Python experiments remain independent regression controls.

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

- `simulation.duration` overrides the network's default run horizon. Optional nonnegative integer `seed` overrides the network seed. A seed is required at build time when any input is stochastic; deterministic inputs do not require one.
- `disruptions` is optional (empty for a control). Each entry names a node, link or explicitly grouped facility and a positive absolute start time and duration, ending no later than the horizon. Multiple windows per target are supported, but must be separated by a positive gap. Native SupplyNetPy outages block new orders, not ongoing shipments, mining or production. No stock destruction or capacity changes are enabled.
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

Warehouses/distributors use the native inventory-node class and default supplier selection. Link ordering sets primary and fallback routes; no optimization or governance is implied. A factory must have finite raw-material suppliers, component-producing factories or typed warehouse/distributor lanes covering its bill of materials. Direct manufacturing stages are supported through the adapter below. Inventory sites in the reference network hold the same single finished product, not separate SKU balances. Multiple instances of the same product definition are constructed independently per factory to avoid shared mutable price fields.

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

This supports direct factory-to-factory flows for acyclic multi-stage BOMs, with one output SKU per factory. Intermediate-product warehousing and multi-SKU stocking are now supported through the facility adapter below. Comprehensive work-in-progress/economic accounting and dynamic supplier qualification or topology changes are not implemented. A pre-existing, eligible alternate supplier is not the same as an unqualified supplier that is activated by a governance decision; the latter belongs in the future action interface. Native non-destructive disruptions continue already accepted shipments and production.

## Multi-product facilities and component warehouses

[multiproduct_warehouses.yaml](configs/multiproduct_warehouses.yaml) represents 8 physical facilities using 10 native nodes and 11 links. A physical site may group multiple independent, explicitly SKU-typed inventory lanes. Each lane is a native single-SKU warehouse, distributor or retailer node with its own replenishment policy, capacity, holding cost, stock and supplier links. No new inventory engine or duplicated stock is introduced.

```yaml
facilities:
  - id: W1
    name: Primary component warehouse
    members: [W1_C1, W1_C2]
nodes:
  - id: W1_C1
    name: Primary C1 stock
    node_type: warehouse
    sku: C1
    capacity: 200
    initial_level: 100
    inventory_holding_cost: 0.05
    replenishment: {type: ss, s: 80, S: 200}
    product_buy_price: 8
    product_sell_price: 10
  # W1_C2 is a separate node with sku: C2 and its own inventory settings.
```

The facility ID identifies a physical location; transport links and demand streams reference individual SKU lane node IDs. Members must be distinct explicitly typed inventory nodes of the same type, with one lane per SKU and no overlapping group memberships. The SKU may be a raw material or manufactured product. Links into typed inventory require the upstream output SKU to match; typed storage cannot send to an untyped inventory destination. Factory BOM inputs may now come from typed warehouse/distributor lanes. Untyped legacy networks continue to work.

An explicit facility disruption expands to the same native node outage for every member lane, while a node disruption affects one lane only. Overlapping/touching outage windows are rejected after this expansion. These are native supply interruptions: new outbound orders are blocked, but accepted shipments and native inbound replenishment can continue; this is not a complete warehouse shutdown or inventory destruction.

```bash
python -m scsim.network_config configs/multiproduct_warehouses.yaml
python -m scsim.scenario_config configs/scenarios/multiproduct_control.yaml
python -m scsim.scenario_config configs/scenarios/multiproduct_facility_failure.yaml
python -m scsim.scenario_config configs/scenarios/multiproduct_sku_failure.yaml
```

| Scenario (60 days) | Backup C1 ordered | Backup C2 ordered | Customer units fulfilled / demanded |
|---|---:|---:|---:|
| Control | 0 | 0 | 300 / 300 |
| Primary warehouse outage (12–32) | 200 | 100 | 300 / 300 |
| Primary C1 lane outage (12–32) | 200 | 0 | 300 / 300 |

Checkpoint snapshots show grouped facility status and per-SKU stock, reserved capacity, inventory position, pending order count, and derived inbound outstanding/queued/in-transit units. The pipeline numbers use placed minus received minus dropped units, subtracting queued backorders for in-transit estimates; they are cumulative-counter reconciliations for unreset deterministic inventory lanes, not independent shipment tracking. Native node counts count SKU lanes; `num_of_facilities` separately counts physical facilities, grouping their member lanes. Facility-level status is active, inactive or partial.

Tests also exercise different demand streams in a two-SKU retail facility and check component stock and BOM balances in all three scenarios. The adapter supports dedicated per-SKU capacity, not a shared storage/labor/transport resource, cross-SKU substitution, joint ordering, or multiple outputs per production line.

## Stochastic demand and transportation

Scalar settings remain valid. The link `lead_time`, demand `order_interval` and demand `order_quantity` fields also accept a mapping:

```yaml
simulation: {duration: 60, seed: 42}
# Example input fields (time unit is days):
# order_interval: {distribution: exponential, mean: 1}
# order_quantity: {distribution: discrete_uniform, low: 3, high: 7}
# lead_time: {distribution: triangular, low: 1, mode: 2, high: 3}
```

| Distribution | Parameters |
|---|---|
| constant | value |
| uniform | low, high |
| discrete_uniform | low, high (inclusive integer bounds) |
| triangular | low, mode, high |
| exponential | mean |
| empirical | values (nonempty list, equally likely sampling with replacement) |

All values and bounds must be positive and finite, and ordered bounds/mode must be valid. Continuous quantity distributions generate fractional units; use discrete_uniform or integer empirical values for indivisible products. Empirical sampling accepts manually supplied data values, not a fitted distribution or an Excel import. Manufacturing/extraction durations and quantities remain constants in this version. Recurring stochastic disruptions use the same distributions, as described below.

The adapter uses a fresh Python random.Random per entity/parameter with a stable SHA-256-derived seed (root seed, entity type, ID, field). Thus draws on a route do not consume the random numbers for customer demand, and changing the declaration order does not shift the RNG streams for existing IDs. Native constructor probes preview but do not consume the first simulated draw. The scenario seed overrides the network default. Every checkpoint records per-stream draw counts and SHA-256 sample-sequence digests; they help verify replay without retaining every draw. For formal reproducibility, record the Python, dependency and code versions; this does not promise cross-version bitwise identity. Per-link sequences are aligned by draw index, not business-order identity, so different policies may consume different numbers of transport draws. Demand streams remain paired when their parameters, IDs, horizon and seed are unchanged.

[stochastic_reference.yaml](configs/stochastic_reference.yaml) is the synthetic 13-site reference network with exponential customer interarrival times, discrete-uniform quantities and triangular transport times. Run:

```bash
python -m scsim.network_config configs/stochastic_reference.yaml
python -m scsim.scenario_config configs/scenarios/stochastic_control.yaml
python -m scsim.scenario_config configs/scenarios/stochastic_shared_material_failure.yaml
```

| Seed | Scenario | Customer units demanded | Fulfilled | Lost |
|---:|---|---:|---:|---:|
| 42 | Control | 1283 | 1260 | 23 |
| 42 | B1 failure (20–50) | 1283 | 1152 | 131 |
| 43 | Control | 1330 | 1301 | 29 |
| 43 | B1 failure (20–50) | 1330 | 1273 | 57 |

Within each paired seed, demand is identical across disruption conditions; tests compare every customer's arrival and quantity fingerprints, including checkpoint values. These two example replications demonstrate deterministic replay, not a statistical estimate of resilience or empirical calibration. Independent replicated experiments and uncertainty summaries are later work.

See [PROJECT_NOTES.md](PROJECT_NOTES.md) for the roadmap.

## Paired replication experiments

The experiment runner compares scenario outcomes under matched exogenous customer demand, using a fresh simulation per scenario and seed. The example uses the stochastic reference network and a 30-day shared-material supplier outage, with 30 independent seed blocks (60 simulations).

```bash
python -m scsim.experiment_config configs/experiments/shared_material_paired.yaml --output results/shared_material_paired
```

An experiment file references scenario YAML files relative to its own location. The named baseline must match one of the scenario names.

```yaml
schema_version: 1
name: shared_material_paired
baseline: stochastic_control
replications: 30
seed_start: 42
scenarios:
  - ../scenarios/stochastic_control.yaml
  - ../scenarios/stochastic_shared_material_failure.yaml
```

Alternatively, replace `replications` and `seed_start` with an explicit list such as `seeds: [42, 43, 44]`. Seeds must be distinct nonnegative integers. The runner overrides the seed in each scenario, requires matching durations and demand models/IDs, and checks final per-demand order counts and random-stream digests before accepting paired results. Other random streams align by stable entity ID and draw index, not necessarily by business order identity. Scenarios can differ in their supply topology or disruption schedule.

The output directory must be new; existing results are never overwritten. Output files:

| File | Contents |
|---|---|
| `runs.csv` | One row per scenario and seed, including customer-demand/disruption fingerprints, outage-window count and metrics |
| `summary.csv` | Per-scenario metric summaries |
| `pairs.csv` | One row per nonbaseline scenario and seed; metrics are scenario minus baseline; also records whether outage schedules matched |
| `paired_summary.csv` | Summary of the per-seed differences against the baseline |
| `sourcing.jsonl` | Per-run accept/deny audit of sourcing decisions and final relationship states |
| `disruptions.jsonl` | One record per run: generated episodes, effective native outage windows, RNG digests and schedule fingerprint |
| `manifest.json` | Effective seeds, input definitions and SHA-256 hashes, interpreter/dependency versions, Git revision/dirty status where detectable, and method definitions |

The summaries report n, mean, sample standard deviation, extrema and nominal two-sided 95% Student t confidence intervals. The interval is computed on independent seed blocks (paired differences for comparisons), not on individual customer orders or checkpoints. For unlisted degrees of freedom, the runner uses the next lower tabulated t degrees of freedom, giving a slightly conservative critical value without an additional statistics dependency. Undefined metrics are omitted from their respective summaries; fewer than two observations leave the SD and interval blank. Fill rate is the mean of per-replication percentages, not a pooled ratio; paired differences in fill rate are percentage points. Intervals are unadjusted for multiple comparisons, not clipped to metric bounds, and assume independent replications and approximately normal sampling distributions of the means.

Example independent run (seeds 42–71, published SupplyNetPy 0.5.1): control mean customer fill rate 99.05%; disrupted mean 89.23%; paired mean difference -9.81 percentage points (95% CI -11.72 to -7.90). The outage reduced fulfillment by a mean of 118.27 units (95% CI for scenario-minus-control -141.58 to -94.95). All 30 pairs matched on customer-demand inputs. These are simulated synthetic results, not empirical estimates or evidence of the effect of governance policies.

Native cost, revenue, lost-sales and backorder metrics retain SupplyNetPy's aggregation semantics and are explicitly prefixed `native_`. They should not be interpreted as independently reconciled consolidated accounts. For an editable backend, the manifest attempts to record the checkout revision and dirty state; a null value means it could not be determined. Record the editable fork revision manually if needed, and keep private calibrated inputs and outputs out of this public repository. Runs execute sequentially; a scaling benchmark remains future work.


## Stochastic disruption models and replay

A scenario may include `disruption_models` alongside its explicit `disruptions`. Each uniquely named model starts up at time zero, waits for a sampled uptime, then fails for a sampled duration; it repeats until the horizon. Both fields accept the same positive scalar/distribution syntax as demand and transportation.

```yaml
disruption_models:
  - id: shared_material_B
    targets: [{target_type: node, target: B1}]
    uptime: {distribution: exponential, mean: 20}
    duration: {distribution: triangular, low: 4, mode: 10, high: 20}
  - id: regional_A
    targets:
      - {target_type: node, target: A1}
      - {target_type: node, target: A2}
    uptime: {distribution: exponential, mean: 45}
    duration: {distribution: discrete_uniform, low: 3, high: 10}
```

Exponential uptime represents constant failure hazard while that model is up (mean 20 days, rather than a 20-day period or fixed annual probability). Multiple targets in a model fail together, modeling a common-cause shock. Targets can be nodes, links, or physical facilities. Distinct model IDs have independent uptime and duration streams; declaration order and unrelated model additions do not shift existing draws. Models are realized **before** the native simulation starts, independent of demand and controller actions. Overlapping/touching generated windows and explicit windows are unioned for each expanded native target; existing validation of explicit-only schedules remains unchanged. Episodes crossing the horizon are truncated and their original sampled duration remains recorded. More than 100,000 episodes per model are rejected to prevent accidental runaway schedules.

Severity currently means complete native non-destructive outage, with duration and scope parametrized; partial capacity degradation, destruction, conditional failure hazards, and policy-driven repair are not implemented. Accepted orders/production may continue under native outage semantics. Scheduled downtime is not necessarily identical to native completed-outage statistics (a final recovery at the exclusive horizon is not processed).

```bash
python -m scsim.scenario_config configs/scenarios/stochastic_recurring_disruptions.yaml
python -m scsim.experiment_config configs/experiments/recurring_disruptions_paired.yaml --output results/recurring_disruptions_paired
```

To replay the exact effective windows, materialize a configuration without stochastic disruption models (JSON is valid YAML; the network path is resolved to an absolute path):

```bash
python -m scsim.scenario_config configs/scenarios/stochastic_recurring_disruptions.yaml --realize-only > results/replay.yaml
python -m scsim.scenario_config results/replay.yaml
```

Create the results directory first if needed. The Python equivalent is `materialize_scenario(load_scenario(path))`. For comparing decision policies exposed to identical failures, set `require_matched_disruptions: true` in the experiment YAML; the runner rejects pairs with different effective schedule fingerprints. Leave it false (default) when deliberately contrasting disrupted and undisrupted scenarios. The realized windows and episodes for each run are saved in `disruptions.jsonl`; use the recorded seed and input manifest to replay demand and other streams as well.

Synthetic validation (30 matched seed blocks, 42–71): 104 generated episodes, control mean fill rate 99.05%, disrupted mean 98.10%; paired difference -0.94 percentage points (nominal 95% CI -1.63 to -0.26). This is a reproducibility demonstration, not calibrated failure probabilities or evidence about governance policies.


## Governed supplier qualification and activation

A candidate buyer–supplier relationship can exist in the physical topology yet remain unavailable for procurement. Governance is scoped to individual **link IDs** (one supplier may be active for one buyer but unqualified for another). A scenario's optional `sourcing` block declares managed relationships, initial states, authority by actor and relationship, and scripted requests.

```yaml
sourcing:
  relationships: {LA2: unqualified}
  authorities:
    procurement: {LA2: [qualify, activate, deactivate, disqualify]}
    local_planner: {LA2: [qualify, activate]}
  actions:
    - {at: 13, actor: local_planner, link: LA2, action: qualify}
    - {at: 13, actor: local_planner, link: LA2, action: activate}
```

Allowed transitions:

| Action | From | To |
|---|---|---|
| qualify | unqualified | qualified |
| activate | qualified | active |
| deactivate | active | qualified |
| disqualify | qualified | unqualified |

Every action requires explicit authority for the actor, link and action. Unknown actor, unmanaged relationship, unauthorized action, or invalid state transition is refused and logged, not silently applied. Qualification is an administrative state (not an empirical supplier certification assessment). Links not listed in `relationships` retain their ordinary eligible behavior and cannot be changed by the controller. Managed links are still physically constructed; activation enables **new** orders only if the native route and source are operational. Native outage recovery cannot change qualification or activation. Deactivation prevents new orders but does not cancel previously accepted orders, production or in-transit shipments. Activation wakes the native buyer's replenishment policy; it does not force an order or change its quantity. The adapter wraps each managed native link's `can_take_order` method before event execution, with no changes to SupplyNetPy itself.

Requests execute in time order, preserving YAML order for ties. Time-zero requests are applied before native simulation events. Later requests run as ordinary SimPy events; their relative ordering with other simultaneous native events follows SimPy scheduling, and checkpoints at the same timestamp describe the state before those events. Actor identities are trusted simulation inputs, not an authentication/security boundary. An external caller can submit an action at a paused simulation boundary using `network["sourcing_controller"].apply(actor, link, action)` after `build_scenario`. State and audit copies are available through `snapshot()` and `audit`. Direct manipulation of native objects by trusted Python code is outside this authority layer. The external observation/step/action API, approval workflow delays, dynamic creation of new physical nodes/links, split purchasing, qualification criteria and external control of native order quantities are future work.

```bash
python -m scsim.experiment_config configs/experiments/sourcing_authority_paired.yaml --output results/sourcing_authority_paired
```

The synthetic deterministic comparison uses the same 44-day network, 220 units of customer demand, identical 20-day supplier outage, and identical requests in both scenarios. Central authority denies the local planner's requests at day 13 and procurement authorizes them on day 28; delegated authority allows the day-13 requests. Later duplicate procurement attempts in the delegated case are refused as invalid transitions. The only difference in configuration is the local planner's permissions (aside from scenario names).

| Metric | Centralized | Delegated |
|---|---:|---:|
| Customer units fulfilled | 210 / 220 | 220 / 220 |
| Customer fill rate | 95.45% | 100% |
| Accepted actions | 2 | 2 |
| Denied actions | 2 (not authorized) | 2 (invalid transition) |

The delay is illustrative, chosen to exercise service impact: an earlier central approval on day 22 also filled all demand in this fixture. This is one deterministic seed block, not evidence that delegated governance is generally superior; no confidence interval is reported. `require_matched_disruptions: true` verifies the paired outage schedule, and the runner always verifies matched demand. Action counts appear in CSV metrics, while `sourcing.jsonl` retains per-action time, actor, relationship, transition, decision/reason, orders placed as of the request, physical/order availability and final state. Checkpoint snapshots expose managed relationship state separately from native physical status.
