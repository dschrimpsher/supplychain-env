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

Alternatively, replace `replications` and `seed_start` with an explicit list such as `seeds: [42, 43, 44]`. Seeds must be distinct nonnegative integers. The runner overrides the seed in each scenario, requires matching durations and demand models/IDs, and checks per-demand offered arrival times/quantities and random-stream digests before accepting paired results (including customers rejected by disrupted retailers). Other random streams align by stable entity ID and draw index, not necessarily by business order identity. Scenarios can differ in their supply topology or disruption schedule.

The output directory must be new; existing results are never overwritten. Output files:

| File | Contents |
|---|---|
| `runs.csv` | One row per scenario and seed, including customer-demand/disruption fingerprints, outage-window count and metrics |
| `summary.csv` | Per-scenario metric summaries |
| `pairs.csv` | One row per nonbaseline scenario and seed; metrics are scenario minus baseline; also records whether outage schedules matched |
| `paired_summary.csv` | Summary of the per-seed differences against the baseline |
| `sourcing.jsonl` | Per-run accept/deny audit of sourcing decisions and final relationship states |
| `disruptions.jsonl` | One record per run: generated episodes, effective native outage windows, RNG digests and schedule fingerprint |
| `resilience.jsonl` | Per-run customer-service, recovery, exposure, transport-cost reports and per-demand totals |
| `resilience_bins.csv` | Arrival-cohort service and transaction-time transport cost by configurable time bin |
| `episodes.jsonl` | Completed external-policy episode replay records (only for callback-driven experiments) |
| `manifest.json` | Effective seeds, input definitions and SHA-256 hashes, interpreter/dependency versions, Git revision/dirty status where detectable, and method definitions |

The summaries report n, mean, sample standard deviation, extrema and nominal two-sided 95% Student t confidence intervals (per-scenario recovery confirmation proportions instead use Wilson score intervals). The interval is computed on independent seed blocks (paired differences for comparisons), not on individual customer orders or checkpoints. For unlisted degrees of freedom, the runner uses the next lower tabulated t degrees of freedom, giving a slightly conservative critical value without an additional statistics dependency. Undefined metrics are omitted from their respective summaries; fewer than two observations leave the SD and interval blank. Fill rate is the mean of per-replication percentages, not a pooled ratio; paired differences in fill rate are percentage points. Intervals are unadjusted for multiple comparisons, not clipped to metric bounds, and assume independent replications and approximately normal sampling distributions of the means.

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

Requests execute in time order, preserving YAML order for ties. Time-zero requests are applied before native simulation events. Later requests run as ordinary SimPy events; their relative ordering with other simultaneous native events follows SimPy scheduling, and checkpoints at the same timestamp describe the state before those events. Actor identities are trusted simulation inputs, not an authentication/security boundary. An external caller can submit an action at a paused simulation boundary using `network["sourcing_controller"].apply(actor, link, action)` after `build_scenario`. State and audit copies are available through `snapshot()` and `audit`. Direct manipulation of native objects by trusted Python code is outside this authority layer. The external observation/step/action API described below now uses this controller. Deterministic approval routes are described below. Dynamic creation of new physical nodes/links, split purchasing, qualification criteria and external allocation of order quantities to particular routes are future work.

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


### Three-arm governance authority comparison

```bash
python -m scsim.experiment_config configs/experiments/governance_authority_comparison.yaml --output results/governance_authority
```

The three-arm experiment reuses the original centralized and delegated cases and adds a restricted local planner who may activate LA2 but cannot qualify it. All arms share the physical topology, initially unqualified reserve source, demand (220 units), outage (days 12–32), native replenishment policy, and scripted requests (local planner on day 13; procurement on day 28). Only local permissions and scenario names differ. The reserve is physically available in every arm. Matched demand and disruption fingerprints are required.

| Metric | Centralized | Restricted (activate only) | Delegated (qualify + activate) |
|---|---:|---:|---:|
| First accepted activation day | 28 | 28 | 13 |
| Units served | 210/220 | 210/220 | 220/220 |
| Fill rate | 95.45% | 95.45% | 100% |
| Unfulfilled units at horizon | 10 | 10 | 0 |
| Time below 95% on-time fill target (days) | 2 | 2 | 0 |
| Post-outage confirmation delay (days) | 4 | 4 | 2 |
| Observed transport charges | 150 | 150 | 225 |
| Local denied requests | 2 | 2 | 0 |

In the restricted arm, qualification is unauthorized and activation fails its state prerequisite; the central arm denies both actions for authorization. In the delegated arm both local actions succeed, while later duplicate procurement actions are invalid transitions. Thus each arm has two accepted and two denied requests overall; audit reasons, actors, and timing distinguish them. Recovery uses daily arrival cohorts, immediate-delivery deadline, a 95% threshold, and two qualifying bins after the last outage ends. It is confirmation delay from day 32, not the interval from first service loss. Transport charges are independently observed order/dispatch charges, not total financial cost.

An additional regression test shows that restricted activation succeeds on day 13 if the reserve is already qualified (220 units served), a mechanistic check for a future factorial experiment. The three-arm result is a **single deterministic synthetic contrast**, not a new empirical result or general claim that more authority is always better. In this particular experiment the procurement request is scripted, not an approval workflow. A 15-day difference in activation timing is illustrative; it should be varied in subsequent experiments. Raw exports: [governance comparison](docs/experiments/2027-01-02_governance_authority/).

### Approval delays and escalation

An optional `sourcing.approval_routes` list defines the organizational route for a specific requester, managed relationship, and action. For example:

```yaml
sourcing:
  relationships: {LA2: unqualified}
  authorities:
    local_planner: {}
    regional_manager: {}
    procurement: {LA2: [qualify, activate]}
  approval_routes:
    - requester: local_planner
      link: LA2
      action: qualify
      stages:
        - {reviewer: regional_manager, delay: 5, decision: escalate}
        - {reviewer: procurement, delay: 10, decision: approve}
  actions:
    - {at: 13, actor: local_planner, link: LA2, action: qualify, mode: approval}
```

Each stage starts after the preceding stage finishes; delay uses simulated time, not wall time. Intermediate stages must escalate; the last stage approves or rejects. Reviewers and requesters must be declared actors, and a final approving reviewer must hold the relevant action permission. Zero-delay stages still execute as SimPy events, not synchronously. Same-time independent requests resolve in event scheduling order (the comparison deliberately submits qualification before activation with identical stage delays). A queued activation does not automatically wait for qualification: prerequisites and permissions are rechecked when applying the transition, and an out-of-order/stale transition can fail. An accepted approval submission means pending, not approved.

External policy: specify `{"type": "approval", "link": "LA2", "action": "qualify"}` to `env.step`. The actor is fixed by the environment, cannot nominate reviewers, and cannot bypass authority by using the direct sourcing action. A policy with direct authority can still use it; routes are optional alternatives, not mandatory gates on an already-authorized action. `available_actions()["approval"]` (present where routes are configured) lists requestable routes and excludes duplicate pending requests of the same actor/link/action. Requests against absent routes are denied and audited. For scripted requests, `mode: approval` uses the same workflow; default `mode: direct` retains old behavior. The external controller disables scenario scripts by default, including scripted requests.

Pending, approved, rejected, and execution-denied requests are separate statuses. An approved request changes relationship state through the normal sourcing controller using the final reviewer's authority, not the requester's. Physical outages continue to gate native orders independently. A request pending at the exclusive horizon remains pending; there is no artificial rejection or completion. Sourcing snapshots include approval records/counts; `get_audit()["approval_actions"]` and experiment `sourcing.jsonl` retain separate submitted, escalated, terminal and denied-request events, with final transition rows cross-referenced by sequence. Live available actions and snapshots contain no future realized stage events. The controller is still a trusted globally observable research interface, not security isolation or actor-specific information filtering.

```bash
python -m scsim.experiment_config configs/experiments/approval_workflow_comparison.yaml --output results/approval_workflow
```

Matched synthetic arms keep infrastructure, offer, outage, permissions and requests identical; only review routes vary. Two local requests are submitted on day 13.

| Metric | Escalated (5+10 days) | Expedited (1 day) | Rejected (1 day) |
|---|---:|---:|---:|
| First activation day | 28 | 14 | None |
| Fulfilled units | 210/220 | 220/220 | 180/220 |
| Unfulfilled units | 10 | 0 | 40 |
| Approval escalations | 2 | 0 | 0 |
| Resolved requests | 2 | 2 | 2 |
| Mean resolution delay (days) | 15 | 1 | 1 |
| Days below target | 2 | 0 | 8 |
| Post-outage confirmation delay (days) | 4 | 2 | 10 |
| Observed transport charges | 150 | 225 | 105 |

An expedited or rejected route can both have short resolution time; do not equate resolution speed with acceptance. The eight additive experiment columns measure submissions, denied requests, escalations, pending, approved, rejected, execution-denied and mean resolved delay (excluding pending; blank when no request resolved). Older raw CSVs retain their original schemas. Raw results: [approval workflow comparison](docs/experiments/2027-01-02_approval_workflow/). This is one deterministic synthetic block, not empirical evidence; the selected delays and decisions are assumed. This version models fixed review paths, not stochastic approval policies, automatic delegation through review decisions, reviewer queue capacity, conditional escalation, cancellation, fees, or qualifying supplier criteria.

### Temporary emergency delegation and revocation

The optional `sourcing.delegation` block declares named, bounded grant templates and optionally scripted management events. A grantor must have the base authority for each delegable action; only the named grantor can grant or revoke the template, the grantee must be different, and no onward delegation of temporary authority is allowed.

```yaml
sourcing:
  relationships: {LA2: unqualified}
  authorities:
    local_planner: {}
    procurement: {LA2: [qualify, activate, deactivate, disqualify]}
  delegation:
    grants:
      - id: emergency_source
        grantor: procurement
        grantee: local_planner
        link: LA2
        actions: [qualify, activate, deactivate]
        max_duration: 20
    events:
      - {at: 13, actor: procurement, grant: emergency_source, operation: grant, duration: 19}
      # Optional early revocation: {at: 14, actor: procurement, grant: emergency_source, operation: revoke}
```

The effective action permission is the union of the actor's base permission and currently valid grants. Grants are specific to a managed relationship, actor, finite positive duration and action list. Duplicate active instances of the same template are denied; renewal after expiry or revocation creates a fresh instance. Overlapping distinct grants are independent. Expiration is enforced on the half-open interval [granted_at, expires_at), including a paused decision at the exact expiry before the ordinary SimPy expiry audit event runs. At the exclusive horizon the expiry event itself is not executed; a grant expiring exactly there is logically expired, while a later expiry remains active as of the cutoff. Revocation/expiration does not undo accepted sourcing transitions or in-flight commitments. The physical supplier/link gate remains independent. Base authority is never revoked by this mechanism.

Scripted delegation events precede ordinary sourcing/approval requests at equal timestamps, with source-list order preserved within each group; they are disabled together with sourcing scripts in the external controller unless `run_scripted_actions=True`. A grantor policy may instead submit `{"type": "delegation", "grant": "emergency_source", "operation": "grant", "duration": 19}` or `{"type": "delegation", "grant": "emergency_source", "operation": "revoke"}` through the same paused API. The actor cannot nominate another grantor or change the template. All governance requests must precede replenishment requests, and order within a batch matters. Current sourcing action masks include active delegated authority; a separate delegation mask lists management actions. The grant's expiry time is a known contractual boundary, not a prediction of when the physical disruption will end. Audit rows retain grant/expiry/revocation/denial and instance IDs; sourcing rows in delegation-enabled scenarios include base/delegated permission provenance and active grant instance IDs.

```bash
python -m scsim.experiment_config configs/experiments/emergency_delegation_comparison.yaml --output results/emergency_delegation
```

| Metric | No grant | Emergency grant | Early revocation |
|---|---:|---:|---:|
| First activation day | 28 | 14 | 28 |
| Fulfilled units | 210/220 | 220/220 | 210/220 |
| Unfulfilled units | 10 | 0 | 10 |
| Time below target (days) | 2 | 0 | 2 |
| Post-outage recovery confirmation (days) | 4 | 2 | 4 |
| Observed transport charges | 150 | 225 | 150 |

This comparison keeps network, outage days 12–32, offered demand, static authority, grant templates and sourcing requests identical. Local qualification and activation requests occur on days 13 and 14; procurement fallback occurs day 28. The emergency grant starts day 13 and expires day 32; the early-revocation arm revokes it at day 14 before the local activation request. A day-33 local deactivation request is denied in all arms; the emergency arm's already-authorized activation remains valid. The grant interval is chosen to coincide with this synthetic outage, but there is no automatic grant or revocation upon physical failure/recovery. An external manager could react to observed events; the fixture scripts it explicitly. This is one deterministic contrast, not empirical or general evidence of optimal delegation. Five additive experiment metrics count granted, revoked, expired, active and denied grant operations/instances. [Raw evidence](docs/experiments/2027-01-02_emergency_delegation/).

### Actor-specific information visibility

Scenarios without a `visibility` block retain the original global observation interface. An optional block defines **live informational access independently of authority**. Static network topology and baseline parameters remain public via `describe()`; dynamic node/link/demand fields are explicitly allowed per actor.

```yaml
visibility:
  actors:
    local_planner:
      nodes:
        F1: [inventory, inventory_position, status]
        A1: [status]
      links:
        LA1: [orders_placed]
      demands: {}
      governance_links: [LA2]
      customer_service: false
```

Each selected entity maps to an explicit list of snapshot field names (see `scsim.visibility.ENTITY_FIELDS`). An omitted entity/field is absent, not zero or inactive; an unlisted actor has an empty live scope. Unknown IDs/fields and duplicate permissions are validation errors. Facility snapshot aliases are empty in scoped mode, because they would otherwise disclose embedded lane data. Static facility topology remains public. `governance_links` allows the administrative state of selected managed relationships, not their physical status. Own sourcing counts, approval request statuses, and delegation instances involving the actor are available independently of physical fields. Global live customer/transport metrics and per-step global deltas require explicit `customer_service: true` (all-or-nothing aggregate access).

In scoped mode the `available_actions` mask is **authorization only**: sourcing lists current permissions without checking relationship transition state, and replenishment lists the static authorized maximum without current headroom or orderability. Approval/delegation masks expose own permitted requests/management actions. Attempted actions are still checked against actual inventory, capacity, physical availability, authorization and state transitions. Own action acknowledgments retain reasons and administrative before/after states but omit native link availability, order counts and global sourcing sequence. The restricted `get_audit()` exposes own external/sourcing actions and related approval/delegation history, while `get_metrics()` excludes retrospective resilience even at completion. The evaluator-only `episode_record()` after completion and native experiment exports retain full audit and metrics, with the actual scoped final observation and replayable decisions.

Visibility is a trusted simulation information model, not authentication or a formal noninterference guarantee. Public static topology/initial parameters, own action feedback, explicitly exposed counters, request IDs, and aggregate data (if granted) can permit inference about other nodes. This version does not model partial static topology, delays, observation noise, stale information, or a shared simultaneous multi-agent environment. Policies only receive the projected description/observation, not native objects. Independent tests exercise empty-scope outage indistinguishability, field validation, facility alias redaction, own governance history, aggregate opt-in, immutable copies, evaluator completeness and replay.

### Matched 2×2 authority × visibility pilot

```bash
python -m scsim.experiments.governance_factorial configs/experiments/governance_factorial.yaml --output results/governance_factorial
```

Four arms cross the local planner's permission to qualify/activate reserve LA2 (absent/present) with visibility of the primary supplier A1's current status (hidden/visible). All four share the same five-site network, native order policies, fixed A1 outage days 12–32, demand model (one order/day, quantity discrete uniform 4–6), administrative reserve initial state, local F1 inventory/status visibility, and scripted procurement fallback on day 28. A validator rejects contrasts that change any other scenario/network input. The **same** externally stepped rule is used in each cell: attempt qualification and activation once when the first observed A1 status is inactive; no local inventory fallback, policy training, or advance knowledge. Hidden status is absence of signal, not a reported healthy supplier. The local policy can attempt unauthorized actions, which are denied and audited.

Thirty matched seed blocks (42–71, four runs per seed, 120 runs) use independent demand streams and identical outage/demand fingerprints within each block. Daily decision boundaries observe the day-12 disruption at day 13, before acting. Means across seed blocks (published SupplyNetPy 0.5.1):

| Local authority | Upstream status | Fill rate | Unfulfilled units | Transport charges |
|---|---|---:|---:|---:|
| No | Hidden | 83.75% | 35.53 | 121.00 |
| Yes | Hidden | 83.75% | 35.53 | 121.00 |
| No | Visible | 83.75% | 35.53 | 121.00 |
| Yes | Visible | 100.00% | 0.00 | 202.67 |

For each seed, interaction = both − authority only − visibility only + neither. Compute condition-specific effects, equally weighted main effects and interaction from the four **paired** observations; aggregate contrasts over seed blocks using the existing nominal two-sided t intervals (not adjusted for multiple metrics/comparisons). Do not treat 120 runs as independent. Fill-rate interaction +16.2543 percentage points (nominal 95% CI 14.9193–17.5892); unfulfilled interaction −35.5333 units (−38.5008 to −32.5659); observed transport charge interaction +81.6667 (77.6734–85.6600). The rule submits two denied requests per visible/restricted run and two accepted requests per visible/authorized run, and no requests when hidden. This is a **mechanism/experimental pipeline check**: the simple rule deliberately depends on the signal and direct authority, so complementarity is expected. It is not evidence that all realistic policies require both factors, or that superior governance is universally optimal. It is not empirically calibrated; outage timing, topology, baseline and policy are fixed; stochastic demand quantity is the only randomized input. Recovery may be censored; primary factorial contrasts do not use recovery time.

The CLI writes ordinary experiment exports plus `factorial_contrasts.csv` and `factorial_summary.csv`. [Retained evidence](docs/experiments/2027-01-02_governance_factorial/): all 120 run rows, cell summary, all seed-level contrasts, factorial summary, manifest and seed-42 four-arm sourcing and episode records. Full detailed output (including all episodes) is reproducible by running the command; only the first seed's detailed audit/replay is checked into the repository.

## Independent resilience measurement

Scenario runs now attach a passive observer to native customer arrival and completed-delivery callbacks and native transport order/dispatch callbacks before advancing the environment. It does not draw randomness, change procurement, or introduce simulation events. It reconciles observed admitted arrivals and deliveries with per-demand native counters, and observed transport orders/charges with native counters. SupplyNetPy itself is unmodified. The adapter is pinned to 0.5.1 and depends on its delivery and order-recording callbacks.

**Important metric correction:** native `demand_by_customers` excludes customers who approach a disrupted customer-facing site and are turned away. The experiment's `customer_demand_units` and fill-rate denominator now count **all offered demand**, including such rejected orders. `native_customer_placed_units` and `customer_rejected_disrupted_units` expose the distinction. Pairing now fingerprints offered arrival time and quantity per customer stream, rather than policy-dependent admitted counts. Old experiment CSVs using the prior denominator or fingerprint should not be combined with new outputs without recomputation; examples where only upstream suppliers failed retain the same denominator. `customer_unfulfilled_units` is units not delivered by the exclusive horizon, not necessarily permanently lost sales.

The experiment may optionally declare measurement settings (shown here with defaults):

```yaml
resilience:
  bin_width: 5
  target_fill_pct: 95
  recovery_bins: 2
  service_deadline: 0
```

Time values use the network's simulation units (days in these fixtures). The service deadline is the allowed delivery delay after arrival, not a new rule imposed on the simulator. For current zero-lead-time, zero-tolerance customer fixtures, the default measures immediate delivery. Python users can override the settings via `run_scenario(scenario, measurement={...})`. All scenarios in an experiment share the same settings. Observation bins start at zero; measurement does not depend on declared checkpoints.

| Metric | Definition |
|---|---|
| Customer horizon fill rate | Delivered by horizon / all offered demand |
| On-time fill rate | Units received by their individual SLA deadline / offered units whose deadline is strictly before horizon |
| Minimum bin fill rate | Lowest on-time unit fill among fully observable, nonempty arrival cohorts |
| Time below target | Sum of observable bin widths where on-time fill is below target |
| Service deficit area | Sum of bin width × max(0, target minus observed fill in percentage points) |
| Outage exposure | Union of scheduled outage time across targets; target-time exposure separately sums each native target's scheduled windows |
| Recovery onset | Delay from final scheduled outage end to start of first confirmed sustained above-target streak |
| Recovery confirmation | Delay from final scheduled outage end to end of the required consecutive full, mature bins meeting or exceeding target, including SLA observation lag |
| Transport charges | Recorded link order charges plus customer delivery dispatch charges, with separate within-outage and after-final-outage sums; also per fulfilled unit |

Deliveries are attributed to the order's arrival cohort, not to the period when delivery happens. This avoids treating catch-up shipments from older orders as service of new demand. A bin is fully observable when its end plus the deadline is no later than the exclusive horizon; rows with no matured demand have an undefined fill rate and break recovery streaks. Time/area metrics use only fully observable, nonempty bins, and report observed time alongside them. Final partial bins can contribute to service/time metrics but not to recovery confirmation. The time bins are retrospective cohort-level measures, not instantaneous physical inventory measures or a live decision observation API.

Recovery is defined after the **last** scheduled outage in a run, not after every overlapping event. No outage yields undefined recovery time/status `no_outage`; an unconfirmed recovery yields a blank time/status `not_confirmed_by_horizon` and the available follow-up time. These are censoring/observation outcomes, not a declaration that the system never recovered. Confirmation and onset times summarized across replications are conditional on confirmation; compare confirmation proportions and follow-up as well. The Wilson interval applies to the per-scenario confirmation proportion (with at least two observations); paired metric differences retain the nominal t method. No survival analysis or imputed recovery time is provided.

Transport charges are observed at order placement/dispatch time, not receipt, and are not a cost of repair, consolidated profit, or the incremental cost of a counterfactual recovery. No internal transfer-payment valuation or opportunity-cost penalty is added. Fewer orders may lower transport costs even while service worsens. The arrival-cohort bins include transport charges separately by transaction time. Aggregate unit fill and per-unit costs pool distinct SKUs; interpret them only when unit weighting is meaningful. Per-demand totals allow disaggregation. The ledger retains arrival and delivery records in memory during a run; large-network/event-volume performance remains unbenchmarked.

### Hand-checkable example

```bash
python -m scsim.experiment_config configs/experiments/resilience_retail_paired.yaml --output results/resilience_retail_paired
```

A 20-day retailer run has 10 units of offered demand every day. The retailer is disrupted on days 5–10. With the default five-day bins, control fill is 100% throughout and outage fill is 100%, 0%, 100%, 100% by cohort. Of 200 offered units, 150 are delivered, 50 are rejected, and fill rate is 75% (not the misleading native placed-demand ratio of 150/150). Time below the 95% target is 5 days, deficit area is 475 percentage-point-days, recovered service starts at day 10 in the observed bins, and confirmation occurs at day 20 (10 days after restoration of physical availability). Total transport charges are 25 control and 20 disrupted; lower transport expenditure here reflects fewer orders, not superior resilience. These are single-seed deterministic results, so there is no uncertainty interval.

The existing 30-pair stochastic shared-material outage now also reports mean time below target (4.83 control, 19.50 disrupted days) and mean deficit area (10.74 vs 531.92 percentage-point-days). With the last outage ending at day 50 and a 60-day horizon, 2 of 30 disrupted runs meet the two-bin recovery confirmation rule by the horizon (6.67%, nominal Wilson 95% CI 1.85%–21.32%); 28 remain unconfirmed at cutoff. The settings and horizon are illustrative, not calibrated methodology or evidence of governance superiority. A longer follow-up horizon would be needed to characterize the remaining recovery times.

```bash
python -m scsim.experiment_config configs/experiments/shared_material_paired.yaml --output results/resilience_reference
```


## External algorithm integration (API v1)

The controller is deliberately framework-independent: no Gym dependency, fixed RL reward, action-vector encoding or optimization solver is required. It accepts a loaded scenario or its YAML path. Ann's code can use a MILP solution, heuristic, or learned policy to construct requests.

```python
from scsim.environment import SupplyChainEnv

env = SupplyChainEnv("configs/scenarios/external_inventory.yaml", actor="planner")
state = env.reset(seed=42)

while not env.done:
    # Replace this example rule with the optimizer or learned policy.
    requests = []
    for option in state["available_actions"]["replenish"]:
        if option["can_order"] and state["nodes"][option["node"]]["inventory_position"] <= 100:
            requests.append({
                "type": "replenish",
                "node": option["node"],
                "quantity": option["max_quantity"],
            })
    result = env.step(requests, duration=1)
    state = result["observation"]

metrics = env.get_metrics()
record = env.episode_record()
```

### Public methods

| Method | Behavior |
|---|---|
| `describe()` | Static topology, BOMs, configured costs/capacities, horizon, actor's own authority and manual-site IDs |
| `reset(seed=None)` | Fresh native network and measurement state; return time-zero observation; None uses configured seed |
| `observe()` | Deep-copied current nodes, links, demand counters, facility/group states, live customer measurements and available action descriptions |
| `available_actions()` | This actor's currently allowed sourcing transitions and manual-order quantity bounds |
| `step(actions, duration)` | Validate request shapes, apply sequential requests, advance same environment to min(now+duration, horizon); return time boundaries, outcomes, realized deltas, next observation and done |
| `get_metrics()` | Current cumulative offered/delivered/rejected demand and transport charges; full retrospective resilience after termination only |
| `get_audit()` | Copy of external action attempts and native sourcing action audit so far |
| `episode_record()` | After completion, export JSON-serializable inputs, effective seed, realized outages, decision batches, audit, final state/metrics and package metadata |
| `replay_episode(record)` | Rebuild and replay recorded decisions; reject if the realized schedule, decisions, audit, metrics or final observation differ |

Time semantics match version-1 scenarios: `reset` observes the initial stock before time-zero events. A step processes events in the half-open interval [start,end), so an outage scheduled exactly at an observation cutoff is not visible as active until a subsequent step processes that event. Submitted decisions are made at the current pre-event boundary, before native events at that timestamp; the native request process and normal SimPy priority/order rules determine whether it ultimately commits. Choose and hold a decision interval fixed for comparative research. A final step is clipped to the horizon; further steps require reset. Shape errors (including unknown keys, duplicate replenishment site in a batch, invalid quantities or zero duration) reject the entire batch before any actions. Well-formed domain denials are individually audited and the step still advances. If a native event fails, the controller fails closed until reset. Time/quantity inputs are ordinary finite Python int/float values, not arbitrary solver objects.

The policy receives the current global physical state, not future realized outages, seeds or RNG digests. It also does not receive full-horizon resilience computed using future schedules. This is not a security sandbox or an information-constrained/POMDP view; trusted Python code that accesses private native state/configuration can bypass the interface. Policy design must avoid using privileged information. Current observations omit exact queued event/remaining-transit times and are not guaranteed to be a complete Markov state; they include cumulative per-link placements and receipts and node-level inventory/pipeline information. The static topology/config describes known distributions and parameters. All returned state and audit records are copies.

### Authorized operational requests

The scenario can opt individual replenishing nodes into **external** quantity decisions:

```yaml
operations:
  manual_nodes: [R1]
  authorities:
    planner:
      R1: {max_quantity: 100}
```

On those nodes the native automatic replenishment policy is disabled at construction. Native extraction, production, transport and customer demand remain autonomous. A factory's replenishment request plans finished product units and the backend calculates each required BOM input. Other inventory nodes continue their configured native policies. Without an external request, manual nodes do not reorder. The limit is **per request/decision boundary**, not a total budget or rate constraint.

Supported requests:

```python
{"type": "sourcing", "link": "LA2", "action": "qualify"}
{"type": "sourcing", "link": "LA2", "action": "activate"}
{"type": "replenish", "node": "F1", "quantity": 30}
```

Sourcing, approval and delegation requests must precede replenishment requests in a batch. The actor is fixed by the env constructor, not provided in a request. A sourcing action must satisfy the existing scoped permissions and relationship state machine. A replenishment request requires a manual site, explicit actor authority, allowed positive quantity, available inventory-position headroom, an active buyer, and eligible native suppliers (every required BOM material for a factory). Submissions use native `place_order` with its selection rule and native process-level rechecks. A submitted request is **not** a guarantee that a purchase was committed or fulfilled; check actual link counters in the resulting state. Specific route/quantity allocation, split orders, production scheduling, rate or monetary budgets, and dynamic physical topology are not yet implemented. A policy cannot use manual replenish requests to compete with native replenishment on uncontrolled sites.

Scripted sourcing requests in the scenario are disabled by default in the external controller so decisions are not duplicated. Explicitly set `run_scripted_actions=True` if a designed experiment includes a scripted authority/approval process alongside the external agent. The existing scenario CLI retains its scripted behavior. A scenario with manual nodes and no external actions is a no-replenishment control at those sites, not the autonomous baseline.

### Paired experiments with a policy callback

The existing experiment runner accepts an optional Python callback factory. It creates a fresh policy for each scenario/seed block using only a copy of the public description:

```python
from scsim.experiment_config import load_experiment, run_experiment, write_results
from scsim.experiments.external_policy import policy_factory

experiment = load_experiment("configs/experiments/external_policy_paired.yaml")
result = run_experiment(experiment, policy_factory=policy_factory,
                        decision_interval=1, actor="planner",
                        policy_id="demo_order_up_to_v1")
write_results(result, "results/external_policy")
```

`policy_factory(description)` returns a callable `policy(observation) -> list[request]`. The runner verifies matched offered demand and optionally identical outage schedules as before. `policy_id` is required for traceability; the experiment manifest records execution mode, decision interval, actor and scripted-action setting. Cite the external policy's own code revision and RNG setup separately. Completed controlled runs produce `episodes.jsonl`, which can replay recorded actions without needing the original policy code. For a single episode use `run_policy(scenario, policy, decision_interval=..., seed=..., actor=...)`. Full resilience is evaluated separately from the policy's decisions; no reward is supplied by the controller.

Executable example:

```bash
python -m scsim.experiments.external_policy --output results/external_policy
```

One 20-day deterministic pair gives 200/200 fulfilled units for both native (s,S) replenishment and the daily external example policy. The external policy submits four orders and incurs 20 transport charges versus 25 native; frequency/event-boundary differences mean these are not equivalent policies and there is no statistical comparison from one seed. [external_factory.yaml](configs/scenarios/external_factory.yaml) demonstrates manual factory quantities and activation of a reserve supplier during an outage.


## Connected-network scaling benchmark

`scsim.benchmark` expands the 13-site stochastic reference into a connected synthetic regional network: three global material suppliers feed many regional cells of three factories, three warehouses and four retailers. Up to nine extra retailers make the requested site count exact. Global supplier stock/capacity and material extraction quantities scale with the number of equivalent regions; downstream operations preserve the reference template. The 1,000-site graph is connected through globally shared material suppliers, not disconnected independent copies. No regional geographical or industrial calibration is implied.

```bash
python -m scsim.benchmark --sites 50 200 1000 --repeats 3 --output results/scaling
```

By default each size runs a control and a shared B-material supplier outage (starting one-third of the 60-day horizon and lasting half the horizon) with 5-day decision boundaries, seed 42 and native replenishment. The external controller is stepped with empty action lists; this measures the simulation and current observation/measurement overhead, **not** optimizer or RL inference time. For every size the benchmark checks identical offered-demand fingerprints across control, outage and repeats. Same-seed repetitions measure runtime variation, not sampling uncertainty in outcomes.

Independent Python 3.12.16, published SupplyNetPy 0.5.1 run, 18 complete episodes (three repeats per size/case, untraced wall-clock timing):

| Sites | Links | Demand streams | Offered units/run | Control median (s) | Outage median (s) |
|---:|---:|---:|---:|---:|---:|
| 50 | 106 | 23 | 7,054 | 0.332 | 0.285 |
| 200 | 451 | 83 | 25,655 | 1.345 | 1.191 |
| 1,000 | 2,291 | 403 | 124,156 | 8.061 | 9.995 |

The 1,000-site control range was 7.908–10.273 seconds; shared-supplier outage range 9.559–11.107 seconds. Each run stepped through 12 decision boundaries and included environment initialization, snapshots and final resilience calculation. Timings exclude initial template creation, export and policy solving. These are measurements on the independent execution host, not a guarantee of laptop performance or a maximum network/event-density limit. The synthetic network sizes change topology/density and demand load; do not compare their fill rates as a scientific scaling effect.

Optional memory profiling (separate run because tracing affects wall time):

```bash
python -m scsim.benchmark --sites 1000 --case control --trace-memory --output results/scaling_memory
```

The separate 1,000-site control memory profile measured 43.67 MiB peak traced Python allocation and 41.55 seconds with tracing enabled. This reports Python traced allocation peak for the constructed controller/episode, excluding initially generated template allocation; it is not full process RSS or memory used by native libraries. Benchmark directories contain CSV timings/metrics, network and demand fingerprints, and a JSON manifest of the input template, configuration and interpreter/package/platform information. Use new output directories for additional runs. Increasing the decision frequency, order event density, horizon, BOM complexity, number of products, or external policy computation can change performance substantially. Empirical calibration, deeper multi-tier industrial validation, parallel episodes and stress limits remain future work.

Recorded independent benchmark evidence: [timing CSV](docs/benchmarks/2026-12-31_scaling.csv), [timing manifest](docs/benchmarks/2026-12-31_scaling_manifest.json), [memory CSV](docs/benchmarks/2026-12-31_memory.csv), [memory manifest](docs/benchmarks/2026-12-31_memory_manifest.json). The separate results are from synthetic inputs only.
