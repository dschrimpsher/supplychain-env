# Supply Chain Environment — Project and Development Notes

Living engineering record for reproducing the testbed, explaining design choices, and tracking validation evidence. This document records what was actually implemented and observed, separately from proposed work. It is not a claim of scientific validation of the complete environment.

## Status — 2027-01-02

- Four deterministic experiments implemented: basic inventory, two-material manufacturing, alternative sourcing, and controlled disruption/recovery.
- Expanded suite: 280 tests passed independently against published SupplyNetPy 0.5.1. Developer reported 218/218 passing on the workstation in 6.82 seconds (2027-01-02); subsequent 62 new tests await workstation rerun.
- Seven pytest cases passed on the developer's Linux workstation against the installed SupplyNetPy 0.5.1 distribution and again after switching to an editable upstream-source checkout at tag `v0.5.1` (developer-reported).
- No local modifications to SupplyNetPy have been required so far. Fork available for investigation and extensions.
- YAML network and scenario loaders implemented; four scenario fixtures reproduce the disruption experiment. 13-site reference network implemented (23 links, four demand streams). Three-stage manufacturing and reserve component source implemented. Multi-SKU grouped facilities and component warehousing implemented. Seeded stochastic demand and transport streams implemented. Paired replication runner implemented and validated on 30 seed blocks. Recurring stochastic disruption models and explicit schedule replay implemented. Relationship-scoped qualification/activation and action authorization implemented. Independent customer arrival/delivery/transport observer, resilience metrics, cohort exports and recovery censoring implemented. External paused decision controller, manually controlled replenishment sites, scoped operational requests and callback-driven paired experiment/replay implemented. Initial connected-network benchmarks through 1,000 sites complete. Next: improved action granularity/observability, empirical calibration, stochastic production and accounting.
- Seeded replay and paired demand are verified, including a synthetic 30-pair replication example. Initial synthetic 50/200/1,000-site performance benchmarks complete. No empirically calibrated study or maximum scaling limit has been established. Framework-independent paused decision API v1 is validated for sourcing and aggregate replenishment; exact supplier allocations, shared resource constraints and richer observation/action spaces remain pending.

## 1. Purpose and scope

Build a headless, configurable discrete-event supply chain environment independently of any learning algorithm, mathematical optimizer, or governance policy. The simulation represents the physical consequences of operational decisions; decision-making and evaluation are separate components.

The goal is to reuse existing simulation infrastructure wherever feasible rather than write a bespoke event engine. Native policies provide an initial deterministic comparator, not the final research decision architecture.

## 2. Technology selection and rationale

- OR-Gym was explored initially. Legacy OpenAI Gym packaging caused installation problems; OR-Gym also centers its interface on reinforcement learning. We chose to evaluate a general supply chain simulator first.
- SupplyNetPy 0.5.1 provides native suppliers, manufacturers, inventory nodes, transport links, demand streams, replenishment policies, disruption support, and statistics on top of SimPy.
- SimPy advances a simulated clock through scheduled events; the environment need not update all nodes on every real-time tick. A future external decision interface may advance it to controlled decision intervals.
- NetworkX supports network representation; NumPy supports numerical work; PyYAML reads versioned network definitions.
- pytest provides deterministic characterization and regression tests. Ruff is available for linting.
- The eventual public interface should be independent of SupplyNetPy's internal objects. First learn the backend through small executable experiments, then introduce an adapter.
- Prefer public APIs, policy extensions, adapters and subclasses before changing the dependency itself. If a backend change is necessary, isolate it in a fork and preserve the unmodified release as a control.

References: [SupplyNetPy source](https://github.com/SupplyChainSimulation/SupplyNetPy), [documentation](https://supplychainsimulation.github.io/SupplyNetPy/), [supplier selection](https://supplychainsimulation.github.io/SupplyNetPy/guide/supplier-selection/), [statistics](https://supplychainsimulation.github.io/SupplyNetPy/guide/statistics/), [release history](https://supplychainsimulation.github.io/SupplyNetPy/changelog/). Documentation may evolve beyond the pinned release; observed behavior and tagged source take precedence.

## 3. Reproducing the baseline

Verified workstation: Pop!_OS/Linux, Python 3.12.3, SupplyNetPy 0.5.1, SimPy 4.1.2, NetworkX 3.7, NumPy 2.6.0, pytest 9.2.0. Full installed package versions are recorded in [requirements.lock](requirements.lock). The project metadata permits Python >=3.11, with 3.12.3 tested on the workstation and 3.12.16 tested independently.

```bash
git clone https://github.com/dschrimpsher/supplychain-env.git
cd supplychain-env
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python -m scsim
python -m pytest -v
```

The lock file was captured from the developer's working environment. A fresh install from it on a different machine has not yet been independently verified. It records versions, not hashes or the Python interpreter itself.

For backend debugging, the developer forked SupplyNetPy and checked out upstream tag `v0.5.1`. The simulator's venv now uses the adjacent source checkout via editable installation:

```bash
# From supplychain-env, with the venv active:
python -m pip install -e ../SupplyNetPy
python -m pytest -v
```

Use `git rev-parse HEAD` and `git status --short` in that checkout to record the actual backend revision and any local changes before each formal experiment. The proposed development branch is `research-dev`; verify the actual branch locally. Use the published package and lock file for a clean release baseline. Editable source changes immediately affect the simulation.

## 4. Incremental implementation and validation

### Experiment 1 — Basic inventory

Source: [basic_inventory.py](src/scsim/experiments/basic_inventory.py); [test_basic_inventory.py](tests/test_basic_inventory.py).

An infinite supplier feeds one retailer. Synthetic deterministic inputs: 50 initial units, capacity 150, (s,S) replenishment thresholds (100,150), 2-day lead time, demand of 10 units per day, 20-day horizon. Unit purchase price 100, sale price 105, transport cost 5/order.

Observed trace: 20 customer orders / 200 units fulfilled, zero lost sales/backorders, 250 supplier units received and 50 still in transit. Physical inventory reconciles: 50 + 250 - 200 = 100. Revenue 21,000, reported total cost 25,435, reported profit -4,435. The automated test checks final inventory, customer demand/fulfillment, lost sales, backorders and revenue.

### Experiment 2 — Manufacturing

Source: [manufacturing.py](src/scsim/experiments/manufacturing.py); [test_manufacturing.py](tests/test_manufacturing.py).

Two suppliers feed a factory that produces one finished product, then ships to a retailer. Bill of materials: 2 units A + 1 unit B per finished unit. Batch size 10, production time 1 day, link lead times 2 days, 5 customer units/day over 20 days. Factory and retailer each begin with 40 finished units; capacities 60 and 40 respectively. Their initial combined finished stock cannot satisfy all 100 customer units without new manufacturing.

Observed trace and manual reconciliation:
- 10 batches / 100 finished products made; 20 customer orders / 100 units fulfilled; no lost sales.
- Factory received 200 units A and 100 units B, all required by completed production. Another 40 A and 20 B were in transit at the cutoff.
- Final factory inventory 40, retailer 20, finished goods in transit 20. Balance: initial 80 + production 100 - customer consumption 100 = 40 + 20 + 20.
- Aggregate available inventory 2060; internal demand [17 orders, 460 units], internal receipts [14 orders, 380 units]; zero reported waste and shortage.
- Reported revenue 5300, total cost 3755.60, profit 1544.40.

Tests assert topology, customer demand/fulfillment, final node inventory, aggregate counts and selected repeatable outputs. Exact raw-material and finished-goods-in-transit conservation were reconciled manually from the trace; automated assertions on native production and material counters are still needed.

### Experiment 3 — Alternative sourcing

Source: [alternative_sourcing.py](src/scsim/experiments/alternative_sourcing.py); [test_alternative_sourcing.py](tests/test_alternative_sourcing.py).

Extend the manufacturing topology to five operational sites and four transport links. A1 and A2 supply the same RawMaterial A definition, B1 supplies B. A1 lead time 4 days, A2 lead time 1 day; baseline transport costs 5 and 15 per order, respectively. Material purchase price stays the same for A1 and A2; only route cost changes.

Three controlled scenarios:

| Scenario | First A link | A1/A2 transport cost | Observed selected supplier |
|---|---|---|---|
| a1_first | A1 | 5 / 15 | A1 |
| a2_first | A2 | 5 / 15 | A2 |
| cost_reversed | A1 | 15 / 5 | A1 |

The tests confirm that, under these conditions, the factory chooses the first eligible supplier by link creation order, does not split A orders, and does not switch based on the tested cost reversal. Per-supplier `demand_received` statistics establish the result; a repeatability test compares supplier orders and selected aggregate metrics. This agrees with the documented limitation that manufacturers do not yet use configurable supplier-selection policies. Disrupted-supplier behavior is characterized in Experiment 4.

Run:
```bash
python -m scsim.experiments.manufacturing
python -m scsim.experiments.alternative_sourcing
python -m scsim.experiments.alternative_sourcing a2_first --trace
python -m pytest -v
```
Trace logging is optional on manufacturing and alternative sourcing; tests use the quiet default. Keep individual traces separate to avoid confusion with a previous run's simulation_trace.log.

### Experiment 4 — Controlled disruptions and recovery (2026-12-31)

Source: [disruptions.py](src/scsim/experiments/disruptions.py); [test_disruptions.py](tests/test_disruptions.py). Extracted `build_network()` from the alternative-sourcing experiment so the same network can be reused with explicit per-node and per-link settings; original `run_sim()` remains a 20-day experiment.

Exact upstream [v0.5.1 source](https://github.com/SupplyChainSimulation/SupplyNetPy/tree/v0.5.1/src/SupplyNetPy/Components) inspected before implementation. Native scheduled disruptions reject new orders, but allow orders already accepted, shipments in transit, mining and ongoing manufacturing to proceed. No stock destruction is enabled. A scheduled disruption repeats after recovery plus the configured interval, so the experimental horizon is deliberately chosen to exclude the next disruption.

**Controlled design:** identical five-node/four-link network; demand 5 units/day; 44-day horizon. Outage starts at time 12 and lasts 20 days (recovery at 32). Snapshots are taken at times 12, 32 and 44, immediately before events at those times; the identical no-disruption case provides the control. Snapshot data copies cumulative order, fulfillment, lost-sales, blocked-order and production counters, node/link states, and factory/retailer physical inventory.

| Scenario | Outage | Customer units delivered (of 220) | Lost units | Manufactured units |
|---|---|---:|---:|---:|
| control | None | 220 | 0 | 200 |
| supplier_failure | A1 | 220 | 0 | 200 |
| link_failure | LA1 | 220 | 0 | 200 |
| both_suppliers | A1 and A2 | 180 | 40 | 150 |

Observed single-failure cases switch to A2 during the outage (200 material A units ordered from A2 over the complete run) and return to A1 on recovery. When both A suppliers fail, no new raw-material orders are sent to A1, A2 or B1 during the disruption. Previously planned production still completes: cumulative production rises from 40 at time 12 to 80 at time 32; customer service remains 160/160 units through time 32. By time 44 cumulative production is 150 and customer service 180/220. Thus lost sales occur in the post-outage recovery interval even though the supplier status is restored. The factory records 5 blocked attempts / 300 requested units; blocked attempts are not unique unmet customer orders.

**Validation:** 9 new cases, 17 total tests passed in an independent Python 3.12.16 environment using published SupplyNetPy 0.5.1, SimPy 4.1.2, NetworkX 3.7 and pytest 9.2.0 (NumPy 2.3.5 and Matplotlib 3.10.8 in that environment differ from the workstation lock). Exact scenario outcomes were added to tests and rerun successfully. The developer's editable fork and full lock-file environment still need to run this expanded suite. No backend modification was made.

```bash
python -m scsim.experiments.disruptions
python -m scsim.experiments.disruptions both_suppliers --trace > disruption_trace.txt 2>&1
python -m pytest -v
```

The CLI emits JSON phase snapshots. With `--trace`, capture both stdout and stderr as above: the native `simulation_trace.log` is reopened for each incremental simulation phase and contains only the final phase. Trace and phase snapshots are sufficient for these characterization tests, not yet continuous event history or a general disruption scheduler. Random disruptions, physical destruction, interrupted in-flight shipments and permanent capacity loss remain separate experiments.

### Experiment 5 — Configuration-driven infrastructure (2026-12-31)

Source: [network_config.py](src/scsim/network_config.py), [configs/](configs/), [test_network_config.py](tests/test_network_config.py).

Version 1 defines materials, products and their bills of materials, operational nodes, directed transport links, demand streams and the run duration. The adapter converts plain YAML data into native SupplyNetPy objects; materials are shared by reference within one network, but every build creates fresh simulation objects. YAML list ordering is preserved because native manufacturing supplier selection depends on the ordering of links. Unknown fields, duplicate keys/IDs, invalid references, invalid numeric inputs and unsupported policies are rejected. YAML uses a safe loader; no arbitrary Python functions are accepted from configuration.

Three synthetic configurations reproduce the basic inventory, manufacturing and alternative-sourcing Python experiments. Changing link order or reversing stored transport costs reproduces the earlier sourcing variants. The regression tests compare native summary metrics, internal flow counts and sourcing order counts against the existing Python models, rather than replacing those models with the new loader. Manufacturing YAML produced 100/100 customer units, 2060 aggregate inventory and reported profit 1544.40, matching the baseline.

Independent validation: 35 passed (17 existing, 18 new) under Python 3.12.16 with published SupplyNetPy 0.5.1, PyYAML 6.0.5, SimPy 4.1.2, NetworkX 3.7, pytest 9.2.0, NumPy 2.3.5 and Matplotlib 3.10.8. Workstation rerun pending. No fork modification or dependency change was required. Configuration version 1 intentionally limits site types to finite/infinite suppliers, factories and retailers with constant demand/transport and native (s,S) policies. No claim of full backend schema coverage, empirical calibration or scale validation.

Next: separate scenario configuration from infrastructure (including replayable outages), then add empirical parameters and independent measurement. Keep the disruption characterization experiment intact until the scenario implementation reproduces its results. The current YAML runner returns native results; it is not yet the long-term decision or observation API.

```bash
python -m scsim.network_config configs/manufacturing.yaml
python -m pytest -v
```

### Experiment 6 — Configuration-driven scenarios (2026-12-31)

Source: [scenario_config.py](src/scsim/scenario_config.py), [configs/scenarios/](configs/scenarios/), [test_scenario_config.py](tests/test_scenario_config.py).

The scenario file references a network file via a path relative to the scenario and supplies a run horizon, optional seed metadata, named observation checkpoints and explicit node/link outage windows. A scenario is separate from the physical network and future governance definitions. The scenario duration overrides the network's default horizon without mutating it. The seed is recorded only; no stochastic random streams are enabled in version 1. All configuration inputs remain synthetic.

SupplyNetPy's native disruption process repeats after recovery. To represent a replayable finite schedule rather than implicitly repeated outages, the adapter maps absolute outage starts to native wait/recovery functions using the SimPy clock. Once the schedule is exhausted the native process waits indefinitely. This also avoids consuming schedule values during the backend constructor's callable-validation probe. Each target may have multiple strictly separated windows; overlapping or touching windows and time-zero starts are rejected because the backend requires a positive delay. Windows must end by the horizon; snapshots at boundaries precede events at that time. New orders are blocked, existing shipments/mining/manufacturing continue, and no destruction is configured.

| Scenario | Fulfilled / demanded units | Lost units | Manufactured units |
|---|---:|---:|---:|
| control | 220 / 220 | 0 | 200 |
| supplier_failure | 220 / 220 | 0 | 200 |
| link_failure | 220 / 220 | 0 | 200 |
| both_suppliers | 180 / 220 | 40 | 150 |

The tests compare all four YAML scenarios to the independent Python experiment, including phase-level stock, sourcing, production, blocked-order, status and customer counters. Additional tests verify two differently timed outages on the same node/link, no unintended recurrence during a longer horizon, fresh builds and repeatability, basic inventory topology compatibility, and invalid inputs. Snapshots are copied generic measurements at named times, not a comprehensive event history.

Independent validation: 57 passed (35 existing, 22 new) on Python 3.12.16 with SupplyNetPy 0.5.1, SimPy 4.1.2, PyYAML 6.0.5, NetworkX 3.7, pytest 9.2.0, NumPy 2.3.5 and Matplotlib 3.10.8. SimPy is now explicitly declared at the already locked version because the scenario adapter directly creates its clock. No backend fork changes or lock-file changes were required. Workstation rerun pending.

```bash
python -m scsim.scenario_config configs/scenarios/both_suppliers.yaml
python -m pytest -v
```

Next: expand supported topology and test a larger reference network, add independent physical/economic metrics, then extend scenario inputs for calibrated demand/lead-time distributions and repeatable stochastic events. Keep structural conditions and external decision authorization separate from disturbance generation.

### Experiment 7 — Interconnected four-tier reference network (2026-12-31)

Source: [reference_network.yaml](configs/reference_network.yaml), [network_config.py](src/scsim/network_config.py), [scenario_config.py](src/scsim/scenario_config.py), [test_reference_network.py](tests/test_reference_network.py).

Extended version-1 node schema with warehouses and distributors (native InventoryNode). Added a 13-site, 23-link synthetic topology with three finite raw-material suppliers (A1/A2 supply A; B1 supplies B), three factories producing one common finished SKU, three warehouses and four retailers. Every factory has an alternative A source but shares a single B source; each warehouse and retailer has a primary and alternate upstream site. R1 and R4 both use W1 as primary. Four constant daily demand streams total 20 units/day, 1200 over 60 days. The design deliberately exposes both routing redundancy and a common upstream dependency. Capacities/lead times/prices are illustrative synthetic inputs.

The pinned backend creates inventory nodes for warehouses/distributors and uses its default SelectFirst routing, with link order defining preferences and automatic failover for inactive routes. The loader now creates a separate Product instance per factory, sharing raw-material identities, because Manufacturer mutates product-level price fields. Inspection of the native Manufacturer.behavior and _raw_material_links implementation shows that every inbound source must expose raw_material; the loader now rejects factory-to-factory inputs and missing BOM material suppliers early. Multi-stage manufacturing and multi-SKU inventories are therefore **not yet supported**; arbitrary-depth supply networks remain a design goal, not a demonstrated capability. The next investigation should determine how to extend product flow without replacing the discrete-event engine.

Expanded checkpoint snapshots with per-link order/receipt counters and per-demand placed/received counts to distinguish alternate-route use and customer-stream outcomes. Compared the same topology and 60-day horizon across three scenarios:

| Scenario | Customer units fulfilled / demanded | Lost units | Manufactured units |
|---|---:|---:|---:|
| reference_control | 1200 / 1200 | 0 | 1480 |
| reference_warehouse_failure (W1, 20–40) | 1200 / 1200 | 0 | 1456 |
| reference_shared_material_failure (B1, 20–50) | 1034 / 1200 | 166 | 1208 |

W1 disruption switches R1/R4 to W2 for 100/120 units ordered, with no new orders to W1 on those links during the outage, then returns to the primary routes. For the B1 outage, no new B orders are placed by any factory during the outage; no customer losses occur through time 40, then 78 units are lost through time 50 and a further 88 after recovery. Losses are concentrated at R1/R4 (70/96 units respectively); R2/R3 remain fully served. At time 60 B1 is active and new B orders have resumed, but buffers and lead times create delayed impacts. This is a deterministic characterization, not empirical evidence or independent conservation/accounting validation.

Independent validation: 68 passed (57 existing + 11 new), Python 3.12.16, published SupplyNetPy 0.5.1, SimPy 4.1.2, NetworkX 3.7, PyYAML 6.0.5, pytest 9.2.0, NumPy 2.3.5 and Matplotlib 3.10.8. No changes to the fork or dependencies. Workstation rerun pending.

```bash
python -m scsim.scenario_config configs/scenarios/reference_control.yaml
python -m scsim.scenario_config configs/scenarios/reference_warehouse_failure.yaml
python -m scsim.scenario_config configs/scenarios/reference_shared_material_failure.yaml
python -m pytest -v
```

### Experiment 8 — Intermediate products and reserve component factory (2026-12-31)

Source: [multistage_manufacturing.yaml](configs/multistage_manufacturing.yaml), [network_config.py](src/scsim/network_config.py), [scenario_config.py](src/scsim/scenario_config.py), [test_multistage_manufacturing.py](tests/test_multistage_manufacturing.py).

The earlier limitation was at the native manufacturer input interface, not the SimPy event engine. The upstream complex bakery example has only one actual Manufacturer: flour, sugar and yeast sites are modeled as infinite suppliers; downstream distributors stock bread without transforming it. For direct component flow, version-1 BOMs now reference either raw material IDs or intermediate product IDs. The adapter constructs a RawMaterial descriptor for each intermediate product, attaches it to each producing native Manufacturer before links are created, and uses the descriptor in downstream Product BOMs. This exposes the upstream factory's actual stock to native ordering, inventory depletion, production and recovery logic. The descriptor is metadata, not a second stock pool or infinite supplier; no extraction process is introduced. Actual purchase costs use the source site's sell price rather than the descriptor's nominal unit cost. No fork changes were required.

The loader validates disjoint product/material IDs, acyclic BOM dependencies, valid input types, complete supplier coverage, and appropriate incoming products. A predecessor may be a finite raw-material supplier or a factory producing the needed component. Factories have one output SKU; component warehouses, multi-SKU inventory sites and arbitrary topology mutation remain unimplemented.

The seven-site/eight-link fixture has 2 raw-material suppliers, 2 competing C1 component factories, a C2 subassembly factory, a P1 final assembly factory and one retailer. BOM per unit: C1 consumes 2 A; C2 consumes 2 C1 and 1 B; P1 consumes 1 C2 and 1 B. 300 customer units are demanded over 60 days. F2 starts with reserve stock and is eligible, but unused in the control.

| Metric | Control | F1 outage (12–32) |
|---|---:|---:|
| Customer units fulfilled | 300 | 300 |
| C1 units produced by F1 | 880 | 480 |
| C1 units produced by reserve F2 | 0 | 480 |
| C1 units ordered from reserve F2 | 0 | 240 |
| C2 units manufactured | 360 | 360 |
| P1 units manufactured | 300 | 300 |

F2 receives no component orders in the control. It is used during the F1 outage; after recovery F3 returns to F1. This demonstrates automatic failover to a pre-existing qualified source, distinct from a candidate supplier that must be enabled, contracted or qualified through an authorized action. The latter should be included in future governance/decision interface design, including approval, onboarding delays/cost and audit history; adding new live nodes/links has not been validated.

Checkpoint snapshots now include input material counts, production-in-progress flags and link backorders. Tests reconcile both scenarios at the final cutoff: all C1 dispatched units balance upstream finished stock/production; C1 and B receipts balance C2 production/remaining inputs, C2 and B receipts balance P1 production/remaining inputs, and final assembly and retail finished stocks balance with deliveries. F3/F4 have no batch in process at the cutoff, and their outgoing shipments each have 20 units in transit (zero queued backorders on these links). These are selected physical balances, not a general independent WIP or consolidated accounting system.

Independent validation: 76 passed (68 existing, with the obsolete factory-to-factory rejection test updated to reject wrong inputs, + 8 new) against Python 3.12.16, published SupplyNetPy 0.5.1, SimPy 4.1.2, NetworkX 3.7, PyYAML 6.0.5, pytest 9.2.0, NumPy 2.3.5 and Matplotlib 3.10.8. No backend or dependency changes. Workstation rerun pending.

```bash
python -m scsim.scenario_config configs/scenarios/multistage_control.yaml
python -m scsim.scenario_config configs/scenarios/multistage_component_failure.yaml
python -m pytest -v
```

### Experiment 9 — Multi-product physical facilities (2026-12-31)

Source: [multiproduct_warehouses.yaml](configs/multiproduct_warehouses.yaml), [network_config.py](src/scsim/network_config.py), [scenario_config.py](src/scsim/scenario_config.py), [test_multiproduct.py](tests/test_multiproduct.py).

Distinguish physical facilities from their inventory operations. Optional sku on native warehouse/distributor/retailer lane descriptions identifies a raw material or product; optional facilities groups disjoint, typed lanes by physical site ID (unique across node/link/demand/facility IDs). A facility has distinct SKUs, one lane per SKU, and members of the same inventory-node type. Each lane owns separate stock, capacity, replenishment parameters, transaction/holding costs and transport relationships. This preserves native SupplyNetPy inventory and SimPy event behavior; no shared stock or newly invented warehouse engine. Typed incoming transfers must match SKU, and typed inventory does not feed untyped inventory. Native direct component-to-factory flow now also accepts typed warehouse/distributor lanes, which advertise the existing stock using the BOM descriptor adapter. Legacy untyped networks remain supported.

Synthetic fixture: 8 physical facilities, 10 native nodes, 11 links; two raw-material suppliers, two component plants, primary and reserve warehouses each holding C1/C2 on independent lanes, one final assembly plant and one retailer. Final product requires 2 C1 and 1 C2. Native backend node category/total counts count inventory operations; num_of_facilities counts groups plus ungrouped nodes. Facility target outages expand to node disruptions for all member lanes; overlapping member/group schedules are rejected after expansion. A lane outage affects only its own SKU. Native disruption semantics are unchanged (blocks new outbound orders but already accepted shipments and inbound procurement may continue); not a physical shutdown.

| Scenario | Reserve C1 orders (units) | Reserve C2 orders (units) | Fulfilled customer units |
|---|---:|---:|---:|
| multiproduct_control | 0 | 0 | 300 / 300 |
| multiproduct_facility_failure (W1, 12–32) | 200 | 100 | 300 / 300 |
| multiproduct_sku_failure (W1_C1, 12–32) | 200 | 0 | 300 / 300 |

Facility status correctly reads inactive during whole-site outage and partial during one-lane outage. Both scenarios return to primary routes upon recovery. Per-SKU snapshots copy physical stock, reserved capacity, inventory position, pending order count, dropped units and derived pipeline balances. Inbound outstanding units = units ordered minus units received minus dropped units; inbound in-transit = outstanding units minus queued backorders. These are counter-based reconciliations for unreset deterministic single-SKU inventory lanes, not directly tracked shipment events. Example control at time 60: W1 C1 has 80 stocked and 120 inbound in transit; W1 C2 has 60 stocked and zero inbound in transit. Inbound pipeline fields are null for factories because unlike input materials should not be combined as interchangeable units.

Tests reconcile component stock at all warehouse lanes and BOM consumption at final assembly in all three scenarios. A separate two-SKU retail-facility test serves C1/C2 as distinct demand streams (240 and 420 units respectively). Invalid SKU routing, group metadata, overlapping facility/lane schedules and repeatability are checked. Shared storage space, labor and transport resources, cross-SKU substitution, joint replenishment and multiple outputs per production line are still open; dedicated capacity is an explicit simplifying assumption.

Independent validation: 93 passed (76 existing + 17 new) under Python 3.12.16, published SupplyNetPy 0.5.1, SimPy 4.1.2, NetworkX 3.7, PyYAML 6.0.5, pytest 9.2.0, NumPy 2.3.5 and Matplotlib 3.10.8. No changes to backend or dependencies. Workstation rerun pending.

```bash
python -m scsim.scenario_config configs/scenarios/multiproduct_control.yaml
python -m scsim.scenario_config configs/scenarios/multiproduct_facility_failure.yaml
python -m scsim.scenario_config configs/scenarios/multiproduct_sku_failure.yaml
python -m pytest -v
```

### Experiment 10 — Seeded stochastic inputs and paired demand (2026-12-31)

Source: [distributions.py](src/scsim/distributions.py), [config_validation.py](src/scsim/config_validation.py), [stochastic_reference.yaml](configs/stochastic_reference.yaml), [test_stochastic.py](tests/test_stochastic.py). Extended network and scenario adapters without a backend or dependency change.

Network lead_time, demand order_interval and order_quantity now accept a positive scalar or a distribution mapping (constant, continuous uniform, discrete inclusive uniform, triangular, exponential, empirical values sampled with replacement). Inputs are validated for positive finite support and ordered bounds. Existing scalar YAMLs are unchanged and require no seed. Stochastic runs require an explicit nonnegative root seed, supplied by the network or overridden by the scenario. Extraction and manufacturing durations remain numeric in the pinned backend; stochastic production, time-varying/correlated distributions, stochastic disruptions and empirical file ingestion remain future work.

Every entity/field is assigned an isolated random.Random generator derived with SHA-256 from a versioned namespace, root seed, entity kind, ID and parameter. No global RNG seeding; separate streams prevent additional transport draws from altering demand. Native constructor probes obtain a preview while restoring RNG state, so not even repeated validation consumes a simulated draw. Generators are armed after native construction and fresh for each build. Checkpoints expose draw counts and a SHA-256 digest of each stream's sample sequence, allowing comparison without storing all samples. Digests include every actual callback draw (including a demand interval used to schedule the next arrival). Per-link random streams match by draw index, not individual business-order identity if a policy changes shipment counts. Preserve the interpreter, dependency and code revisions for formal repeatability; bitwise equivalence across versions is not asserted.

The 13-site reference topology now has a stochastic variant with independent exponential interarrival times (mean 1 day), inclusive discrete-uniform quantities centered at each original daily order size, and triangular transport times (0.5x to 1.5x of original lead time, mode at original). Inputs are synthetic rather than empirically calibrated. The two scenarios reference the same stochastic network and use the same seed for paired comparisons.

| Seed | Scenario | Demand orders / units | Fulfilled orders / units | Lost units |
|---:|---|---:|---:|---:|
| 42 | Control | 254 / 1283 | 250 / 1260 | 23 |
| 42 | Shared B1 failure (20–50) | 254 / 1283 | 233 / 1152 | 131 |
| 43 | Control | 258 / 1330 | 253 / 1301 | 29 |
| 43 | Shared B1 failure (20–50) | 258 / 1330 | 248 / 1273 | 57 |

For seed 42 the test compares all four demand streams' interarrival and quantity fingerprints and per-stream demand counts at every checkpoint across control and disruption. Both seeds reproduce identical demand totals within each pair; results differ across seeds. The example results are individual realizations, not a statistical comparison or claim of calibrated fidelity. A formal study must use multiple paired replicates and report uncertainty.

Independent validation: 116 passed (93 existing + 23 new) on Python 3.12.16, published SupplyNetPy 0.5.1, SimPy 4.1.2, NetworkX 3.7, PyYAML 6.0.5, pytest 9.2.0, NumPy 2.3.5 and Matplotlib 3.10.8. Tests cover distribution validation, independent streams and probe behavior, seed precedence/fresh builds, exact replay and paired demand. Native backend unchanged. Workstation rerun pending.

```bash
python -m scsim.scenario_config configs/scenarios/stochastic_control.yaml
python -m scsim.scenario_config configs/scenarios/stochastic_shared_material_failure.yaml
python -m pytest -v
```


### Paired replication experiment runner

Added [experiment_config.py](src/scsim/experiment_config.py), [shared_material_paired.yaml](configs/experiments/shared_material_paired.yaml), and regression tests. A versioned experiment references existing scenarios and names a baseline. Each seed runs every scenario on a fresh environment. Validation requires matching horizon and exogenous demand IDs/distributions; final per-demand placed counts and stream digests must match before computing any paired comparisons. The seed block is the unit of replication.

```bash
python -m scsim.experiment_config configs/experiments/shared_material_paired.yaml --output results/shared_material_paired
```

The runner exports raw run rows, scenario summaries, per-seed differences (scenario minus baseline), paired difference summaries, and a JSON manifest of effective seeds, input definitions/hashes, package versions, and detectable Git revision/dirty state for the project and editable backend. The directory must not already exist. Output contains parsed input definitions; keep private empirical inputs/outputs outside public Git history.

Independent published-package validation (Python 3.12.16, same versions as the preceding stochastic milestone): 60 runs (30 pairs, seeds 42–71); all demand fingerprints matched. The synthetic shared-material outage produced:

| Metric | Control mean | Outage mean | Paired mean difference | Nominal 95% CI on difference |
|---|---:|---:|---:|---:|
| Customer fill rate (%) | 99.05 | 89.23 | -9.81 pp | -11.72 to -7.90 pp |
| Customer fulfilled units | 1196.33 | 1078.07 | -118.27 | -141.58 to -94.95 |

These intervals use sample SD and Student t critical values rounded upward; where the actual degrees of freedom are unlisted, use the next lower tabulated df. No extra statistics package is required. Fewer than two nonmissing replicates leave SD/CI undefined. The intervals are unadjusted for multiple comparisons; independence and approximate normal sampling distributions are assumptions, not verified for all research scenarios. Fill rates are per-replication percentages, not pooled across orders. Native economic metrics remain unvalidated as consolidated accounts. The example is a synthetic disruption contrast, not a calibrated estimate or a test of governance/learning policies.

Independent suite: 133 passed, including 17 new tests for configuration validation, matched demand and mismatches, replay, per-pair differences, statistical edge cases and exports. Workstation rerun with the editable fork remains pending. No SupplyNetPy source changes; sequential execution, stochastic disruptions and scaling benchmarks remain outstanding.

### Recurring stochastic disruptions (2026-12-31)

Added [disruption_models.py](src/scsim/disruption_models.py), optional scenario `disruption_models`, and [recurring paired experiment](configs/experiments/recurring_disruptions_paired.yaml). Each named model alternates independent sampled uptime and recovery durations, starting up at time zero. One model can affect several nodes/links/facilities concurrently (common-cause failure); separate IDs have independent stable streams. This is an exogenous alternating renewal model, not a demand- or policy-dependent hazard. Exponential uptime means constant hazard while the model is up. Models are realized before building the event environment. Generated episodes retain original drawn durations and horizon-clipped endpoints; overlapping or touching windows (including explicit outages) are unioned per native target. Explicit-only validation is preserved. The backend remains unchanged; outage severity is binary, not partial capacity loss or destruction, and in-progress native flows may continue.

`realize_disruptions` produces an auditable schedule; `materialize_scenario` converts it to explicit replay windows. The scenario CLI supports `--realize-only`. Experiments export per-run episode/window JSONL and effective schedule hashes; `require_matched_disruptions: true` rejects pairs with unequal effective schedules for later policy comparisons. The default remains false for deliberately disrupted versus undisrupted comparisons. Demand fingerprints must still match.

Independent validation against published 0.5.1: 148 passing tests, including 15 additions for recurrence, horizon clipping, facility/link targets, common-cause unions, stream independence, replay and experiment exports. The 30-seed example executed 60 runs with identical customer demand within each pair and 104 generated episodes across disrupted runs. Mean customer fill rate: 99.05% control, 98.10% disrupted; paired difference -0.94 pp (nominal 95% CI -1.63 to -0.26 pp). Parameters are synthetic, not inferred from Ann's empirical data. Workstation editable-fork rerun pending. Partial capacity, stochastic production, conditional hazards, explicit repair actions, and scaling remain open.

```bash
python -m scsim.experiment_config configs/experiments/recurring_disruptions_paired.yaml --output results/recurring_disruptions_paired
python -m pytest -v
```

### Governed sourcing relationships (2026-12-31)

Added [sourcing.py](src/scsim/sourcing.py), optional scenario `sourcing` block, and [sourcing authority experiment](configs/experiments/sourcing_authority_paired.yaml). Governance is attached to a pre-existing, physically valid link (buyer–supplier relationship), not to a globally enabled/disabled supplier. Unmanaged relationships retain legacy eligibility. Managed states are unqualified, qualified and active. Qualification, activation, deactivation and disqualification have explicit allowed transitions and per-actor, per-link permissions. The controller gates the native link's `can_take_order` for both factory and inventory replenishment, preserving the physical status, BOM connectivity and accepted shipments. Activation wakes the buyer; it does not place orders itself. Native replenishment still determines quantity and sourcing priority among eligible links. Physical recovery cannot authorize a relationship.

Scripted requests run at declared times with stable list order for ties; time-zero requests are applied before initialization; later same-time native events follow SimPy queue order and checkpoints precede those events. The Python controller also accepts requests at a paused simulation boundary. All attempts record actor, action, time, link, before/after state, accept/deny reason, cumulative link orders, and physical/order availability. The experiment export adds `sourcing.jsonl` and accepted/denied action counts. This is a simulation authorization mechanism, not a security sandbox or user authentication service. The controller assumes trusted adapter use; direct native code access and arbitrary topology mutations are outside scope.

The two 44-day scenarios hold demand (220 units), supplier outage (days 12–32), topology and action requests fixed. Central authority denies the two local requests on day 13 and permits procurement at day 28; delegated authority approves the local requests at day 13 and later declines the duplicate transitions. The resulting fulfillment is 210/220 (95.45%) vs 220/220 (100%). A central approval at day 22 also yielded full fulfillment during development; day 28 was selected as an illustrative delay that exercises service impact. This is deterministic one-seed characterization, not statistical or empirical evidence of governance superiority. Demand and disruption hashes matched; no interval is reported. Independent test suite: 165 passed, 17 new cases, including scope isolation between buyers, invalid actions, separate physical recovery, blocked factory ordering, in-transit preservation for inventory links, and paired audit export. Workstation editable-fork rerun pending. No changes to the backend.

```bash
python -m scsim.experiment_config configs/experiments/sourcing_authority_paired.yaml --output results/sourcing_authority_paired
python -m pytest -v
```

### Independent customer service and resilience measurement (2026-12-31)

Added [resilience.py](src/scsim/resilience.py), event observer and measurement/report functions plus [retailer outage contrast](configs/experiments/resilience_retail_paired.yaml). The observer wraps each live demand's customer and completed-delivery callbacks and link order/customer delivery-cost callbacks before native events execute. There is no change to event order, RNG, or SupplyNetPy source. Observed admitted arrivals, delivered units and transport order counts/total costs reconcile with native counters. It is a version-specific adapter and retains per-order arrival/delivery records in memory; scalability is unbenchmarked.

**Corrected denominator:** native placed customer demand excludes an order refused because its customer-facing site is disrupted. Earlier experiment `customer_demand_units` used that native aggregate. The new metric counts all offered customer demand, including direct disruption rejections; native placed demand and rejected units are separately reported. Pairing now hashes per-stream offered time and quantity sequences, including rejected orders, plus demand-stream digests. Thus direct retailer outage can be compared with its control without a false unmatched-demand failure or inflated fill rate. Old outputs with the prior fingerprint/denominator require recomputation before pooling. The previous shared-material contrast is unaffected because customer-facing sites remained operational.

The experiment-level `resilience` settings (defaults: five-day bins, 95% on-time unit target, two consecutive complete bins, zero-day SLA) define arrival-cohort fill, horizon fill, observed and below-target time, deficit area, scheduled calendar/target outage exposure, post-final-outage confirmed recovery onset/confirmation and follow-up. Delivery is attributed to origin cohort; orders with deadlines at or beyond the exclusive horizon are not mature for SLA evaluation. Empty bins are undefined, and recovery requires consecutive full, fully observable nonempty bins meeting the target. No outage has undefined recovery; unconfirmed recovery is censored, not zero. Time summaries for confirmed runs are conditional, with confirmation proportion reported separately (Wilson intervals for that per-scenario proportion, nominal t elsewhere). No survival estimation. Cost is event-based transport only, including order-time within-outage and post-last-outage charges; not a consolidated cost of recovery. Full economic accounting, per-product weights, time-dependent physical conservation, and dynamic-controller observations remain separate tasks.

Deterministic hand-check: direct retailer outage days 5–10 in a 20-day run with demand 10/day. Native placed demand is 150; offered demand 200, delivered 150, rejected 50, true fill 75%. Cohort fill is 100/0/100/100%; deficit 475 pp-days, 5 days below target, confirmed recovery streak onset day 10 and confirmation day 20. Transport charges 25 control vs 20 disrupted, not cost savings attributable to resilience. Matched offered demand verified.

Reran 30-pair shared-material experiment, 60 simulations with matching offered demand. Mean below target 4.83 vs 19.50 days; mean deficit area 10.74 vs 531.92 pp-days. Of 30 disrupted runs, 2 confirmed service recovery by day 60 (6.67%; Wilson 95% CI 1.85–21.32%), 28 unconfirmed with only 10 days of post-outage follow-up. Those unconfirmed times are not averaged as zero or imputed. Same synthetic inputs, not calibrated resilience estimates. Longer follow-up needed for recovery characterization. Independent published 0.5.1 run: 183 tests passed, 18 additions, including native delayed-delivery reconciliation, direct retailer outage pairing, cohort boundaries, empty/censored bins, overlapping exposure, transport charges, measurement validation, checkpoint independence and exports. Workstation editable-fork rerun pending.

```bash
python -m scsim.experiment_config configs/experiments/resilience_retail_paired.yaml --output results/resilience_retail_paired
python -m scsim.experiment_config configs/experiments/shared_material_paired.yaml --output results/resilience_reference
python -m pytest -v
```

### External decision controller (2026-12-31)

Added [environment.py](src/scsim/environment.py), [operations.py](src/scsim/operations.py), manual site config and example [external policy](src/scsim/experiments/external_policy.py). Controller supports reset/describe/observe/available_actions/step/get_metrics/get_audit/episode_record and replay, with no reward or RL dependency. Current observation contains physical stock, pipeline/counters, relationship states, public topology and actor-scoped action descriptions, but excludes future realized schedules, RNG digests and seeds. Full retrospective resilience is withheld until episode completion; live metrics use incremental customer/transport counters. Observation is global current state, not a complete Markov state or security boundary. Initial observation is pre-event t=0; steps process [now,end), clip final step, and submit requests before same-timestamp native events. Decision intervals must be held fixed across comparisons.

Optional scenario `operations` lists manual replenishment nodes and per-actor per-site maximum request quantities. Native auto-replenishment is disabled only at those nodes at construction; physical production, extraction and flow continue. External actors may submit authorized sourcing state transitions and native aggregate replenishment requests (factory finished units translated via BOM). Requests are checked against site authority, quantity limit, inventory-position headroom, native physical status and eligible suppliers. The quantity limit is per request, not a budget/rate constraint. Sourcing must precede replenishment in a batch and one replenishment per site per step is permitted. Malformed batches are rejected before side effects; valid unauthorized/invalid domain requests are audited and time advances. Accepted submissions are not guaranteed purchase commitments; native source selection and process-level checks remain authoritative. Actor fixed at env creation; arbitrary trusted Python access is outside the gate. Scripted sourcing is opt-in for external episodes; native scripted scenario runs preserve prior behavior.

Paired experiment runner accepts a fresh policy factory, explicit policy ID and decision interval. It uses the same demand/outage matching and independent metrics and exports completed recorded episodes for action replay. The policy gets public description/observation only, not the realized random seed or future schedules. User-controlled policy randomness/code version remain separate research inputs; episode replay reproduces actions rather than retraining. Replayed artifacts compare realized disruptions, action audits, final state and metrics.

Independent published 0.5.1 validation: 208 passing cases, 25 new. Verified manual inventory (no automatic orders, explicit action shipment), factory BOM and reserve activation during a physical failure, script gating, scoped denial and capacity limit, invalid batch atomic validation, stateless snapshots, deterministic reset, stochastic step/checkpoint equivalence and JSON episode replay/export. Example 20-day paired native vs daily external order-up-to rule serves 200/200 both, with 25 native vs 20 external transport charges (4 external submissions). This single deterministic case checks adapter integration, not superiority; decision order/frequency differs from native event-driven rule. Workstation rerun pending. Exact route allocation, order splitting, budgets, partial observability, exact event/remaining-transit observations, production scheduling and Gym/RL integration remain open.

```bash
python -m scsim.experiments.external_policy --output results/external_policy
python -m pytest -v
```

### Connected synthetic network scaling benchmark (2026-12-31)

Added [benchmark.py](src/scsim/benchmark.py). Generated networks have exactly N sites; three shared global A1/A2/B1 suppliers connect regional 10-site cells (factories, warehouses, retailers). Extra retailers fill the requested count and are distributed across regions. Global stock/capacity and extraction quantities scale with region equivalents; other parameters are retained from the stochastic reference fixture. This is a connected, synthetic reference-family workload, not an empirically calibrated large industrial topology.

```bash
python -m scsim.benchmark --sites 50 200 1000 --repeats 3 --output results/scaling
```

18 episodes completed independently using Python 3.12.16 and published SupplyNetPy 0.5.1, 60-day horizon, seed 42, 12 five-day decision steps per run, native policies with no-op external actions. Two cases per size: no disruption and global B1 outage at day 20 lasting 30 days. Each of three repeats uses the same seed for timing repeatability; per-size offered demand fingerprints match across all six runs. Timings include construction/reset, stepped observations and final resilience; exclude template generation, file export and optimizer/RL policy computation. No memory tracing in these time measurements.

| Sites | Regional cells | Links | Demand streams | Offered units | Control median seconds | Shared outage median seconds |
|---:|---:|---:|---:|---:|---:|---:|
| 50 | 4 | 106 | 23 | 7,054 | 0.332 | 0.285 |
| 200 | 19 | 451 | 83 | 25,655 | 1.345 | 1.191 |
| 1,000 | 99 | 2,291 | 403 | 124,156 | 8.061 | 9.995 |

1,000-site min–max wall times: control 7.908–10.273 s; outage 9.559–11.107 s. Same-seed service results repeated exactly within each case. Scaling is a first characterization of this configuration/event volume, not an established capacity limit or engineering SLA. Do not compare different size fill rates as a scientific treatment; topology and load mix differ. Separate 1,000-site control tracing run: 43.67 MiB peak traced Python allocations, 41.55 s traced wall time (not comparable to untraced timings). Excludes pre-generated config and native/process RSS. Raw evidence: [timings](docs/benchmarks/2026-12-31_scaling.csv), [timing manifest](docs/benchmarks/2026-12-31_scaling_manifest.json), [memory](docs/benchmarks/2026-12-31_memory.csv), [memory manifest](docs/benchmarks/2026-12-31_memory_manifest.json). These contain synthetic inputs only. Full independent suite: 218 passing tests, including 10 additions for exact connected sizes, validation, matching, export and heap profile. Broader density/event/horizon sweeps and laptop rerun pending.

### Three-arm authority characterization (2027-01-02)

Added `configs/scenarios/sourcing_restricted.yaml` and `configs/experiments/governance_authority_comparison.yaml` without changing the previous two-arm fixtures or simulator. All arms have the same five-site network, unqualified reserve LA2, 44-day horizon, 220 offered units, A1 outage days 12–32, local requests day 13 and procurement requests day 28. Only the local planner's permissions vary (none, activation only, qualification plus activation). The fixed scripts isolate authority rather than policy learning; a central fallback is scheduled, not an approval workflow.

| Result | Centralized | Restricted | Delegated |
|---|---:|---:|---:|
| First accepted activation day | 28 | 28 | 13 |
| Fulfillment | 210/220 | 210/220 | 220/220 |
| Unfulfilled units | 10 | 10 | 0 |
| Time below 95% service target (days) | 2 | 2 | 0 |
| Post-outage recovery confirmation delay (days) | 4 | 4 | 2 |
| Observed transport charges | 150 | 150 | 225 |

Matched demand and outage fingerprints. All arms have two accepted/two denied actions overall; actor, time and reason show why this aggregate is misleading. Local restricted qualification is unauthorized and activation invalid because qualification is absent; delegated approval succeeds and later duplicate central attempts fail. Daily service cohorts, zero deadline, two consecutive qualifying bins; no claim of superior overall cost, no stochastic inference, and no empirical calibration. A separate regression test changes the initial reserve to qualified in the restricted arm; activation then succeeds on day 13 and all 220 units are served. This establishes a mechanism worth investigating, not a full factorial causal study. The next experiment could cross initial qualification with authority, vary escalation delays, and then introduce independent stochastic seed blocks and adaptive policy baselines.

Evidence: [all nine raw exports](docs/experiments/2027-01-02_governance_authority/). Independent tests: 221 passing (three additions), Python 3.12.16, SupplyNetPy 0.5.1, SimPy 4.1.2, NetworkX 3.7, PyYAML 6.0.5, NumPy 2.3.5, Matplotlib 3.11.2. Evidence produced from unchanged simulator source at prior repo revision `d4eaba958e4ed5d8d452d76a95106620cba245c4` plus new configs, in a materialized checkout without Git metadata; manifest revision is therefore null. No change to dependency or simulator source. User's full 218-test baseline passed locally in 6.82 s; fresh 221-test workstation run pending.

### Event-driven approval and escalation (2027-01-02)

Added optional relationship/actor/action-scoped approval routes with sequential deterministic review stages and simulated delay. Intermediate stages escalate, final stage approves or rejects. A final approver must have the appropriate existing permission, and execution rechecks the sourcing transition. Separate request audit, per-request status, escalation counts, terminal latency and pending-at-horizon records. Routes cannot be chosen by a requester; no implicit authority transfer. Direct requests are unchanged. Scripted mode and external `type: approval` requests use the same implementation; fixed actor identity, duplicate pending checks, and replay preserved. No backend fork changes. Live observations expose current request states and eligible request types, not precomputed future review events. Role-specific visibility remains pending.

Three-arm matched experiment: 44-day network, LA2 initially unqualified, A1 outage days 12–32, both local requests day 13, same authority and physical inputs. Expedited one-day approval enables LA2 at day 14 (220/220 units served), five-day escalation then ten-day approval enables LA2 at day 28 (210/220), one-day rejection leaves LA2 inactive (180/220). Mean resolved delays 1, 15, and 1 days respectively; post-outage recovery confirmation 2, 4, and 10 days; transport charges 225, 150, and 105. All demand and disruption fingerprints match. No stochastic or empirical interpretation. Requests for qualification and activation are distinct and submitted in order with identical stage delays; reversed order demonstrates execution denial for an invalid transition. Pending intervals crossing the exclusive horizon are right-censored and excluded from the completed-delay mean. Fixed reviewer decisions are illustrative, not endogenous learning or real approval policy validation.

Evidence: [nine raw exports](docs/experiments/2027-01-02_approval_workflow/). Materialized source based on `d26b09ffd2c1c955128d0ccd9b0af8723bc4eaf9` plus approval implementation/configs; no Git metadata in execution directory, manifest revision null. Python 3.12.16, SupplyNetPy 0.5.1, SimPy 4.1.2, NetworkX 3.7, PyYAML 6.0.5, NumPy 2.3.5, Matplotlib 3.11.2. 237 independent tests passed (16 additions) including validation, comparison/export, duplicate/unauthorized requests, stale transition, horizon cutoff, external stepping, reset and exact replay. Workstation rerun pending. Future: dynamic emergency delegation and revocation, state-dependent approval policies, reviewer contention/queues, stochastic review timing, cancellation, criteria and costs, actor-specific observation, factorial design.

### Temporary emergency delegation and revocation (2027-01-02)

Added opt-in named grant templates with explicit grantor/grantee/link/action scope and maximum finite duration. Only grantor with static base permission can grant/revoke, no transitive delegation. Effective authority is base plus valid grants; individual instances last [start, expiry), even before expiry callback at a paused boundary. Distinct overlapping grants remain independent. Revocation and expiry remove authority, not previously executed sourcing decisions or physical availability. Scripted delegation events precede sourcing requests on timestamp ties; the external policy may issue scoped management actions with fixed actor identity. Script disabling suppresses both scripted delegation and sourcing. Separate grant audit and sourcing permission provenance, plus five additive experiment metrics. Known contractual expiry is observable; no automatic outage-triggered change or actor-specific visibility yet.

Three matched 44-day arms: no grant, emergency grant day 13–32, early revocation day 14. Identical static authorities, grant templates, unqualified reserve, demand 220 units, A1 outage day 12–32, local requests day 13 qualify/day 14 activate, procurement fallback day 28, local deactivation attempt day 33. Early revocation happens before same-time activation; qualification persists. Full emergency grant serves 220/220 versus 210/220 in other arms; first activation days 14 versus 28; recovery confirmation 2 versus 4 days; observed transport charges 225 versus 150. Local deactivation after expiry is denied; reserve stays active. Demand/disruption fingerprints match. Fixed timings deliberately exercise mechanism; no empirical calibration or stochastic inference.

Evidence: [nine exports](docs/experiments/2027-01-02_emergency_delegation/). Source materialized at prior revision `52c6356714eb9631a2ec9d689c43bcc34dbb6efc` plus new code/configs, without Git metadata (manifest revision null). Python 3.12.16, SupplyNetPy 0.5.1, SimPy 4.1.2, NetworkX 3.7, PyYAML 6.0.5, NumPy 2.3.5, Matplotlib 3.11.2. 255 independent tests passed (18 additions including parameterized cases), covering matching/export, exact expiry, explicit revocation, overlapping grants, renewal, base permission and physical isolation, actor spoofing, horizon, invalid config and external replay/reset. Workstation rerun pending. No backend change. Next: actor-specific visibility with an explicit information-access model, then factorial experiments over governance conditions with stochastic seeds and baseline policies.

### Actor-specific live information (2027-01-02)

Opt-in `visibility.actors` maps actor to node/link/demand field allowlists, administrative relationship IDs, and explicit global customer-service access. Missing grants and unlisted actors deny live data; no visibility block preserves global mode. Static topology and parameters public. Scoped masks expose only current authorization (no physical orderability, transition-state mask or headroom); actual execution checks remain unchanged. Facility aliases suppressed; own action feedback and relevant request/grant status visible, native link counters/availability removed from acknowledgements. Global live metrics/deltas opt-in, retrospective report and complete audit evaluator-only after episode completion. Scoped final observations and full evaluator record are replayable. No security/noninterference claim: static topology, own action outcomes, IDs and permitted aggregates can imply hidden state. Simultaneous multi-agent execution, delayed/noisy observations and private static topology remain open.

269 independent tests passed (14 additions). Verified hidden upstream outage indistinguishability in empty-scope no-op observations and action masks, explicit grants, validation, facility alias and audit filtering, aggregate opt-in, replay and evaluator completeness. No modification to native backend or dependency. Workstation rerun pending. Next: matched factorial pilot crossing visibility with sourcing authority, holding policy and physical configuration fixed; empirical data validation separate.

### Matched factorial pilot (2027-01-02)

Implemented four cells crossing local qualification/activation permission (A0/A1) with upstream status visibility (V0/V1), same simple signal-triggered external policy, common scripted central fallback day 28, identical native replenishment, five-node topology, initially unqualified LA2, A1 outage day 12–32. Quantities drawn discrete uniform 4–6 per day, otherwise deterministic. 30 matched four-arm seed blocks 42–71 (120 runs); all demand/disruption fingerprints matched. Daily policy attempts once when A1 status becomes inactive and visible (day 13); no local fallback, no policy learning. The validator removes only name and the two intended factors before comparison. Native status spelling verified as inactive; an initial development run using a wrong signal label was discarded and the corrected full experiment rerun before recording evidence.

Means: A0V0/A1V0/A0V1 all 83.7457% fill, 35.5333 unmet units, 121 transport charges; A1V1 100% fill, zero unmet, 202.6667 transport charges. Two denied requests in A0V1; two accepted in A1V1; no attempts in V0. Within-seed interaction (A1V1 − A1V0 − A0V1 + A0V0): +16.2543 pp fill (nominal 95% CI 14.9193–17.5892), −35.5333 units unmet (−38.5008 to −32.5659), −658.6667 pp-days deficit (−712.9335 to −604.3998), +81.6667 transport charges (77.6734–85.6600). Conditional effects and equally weighted main effects also exported; use independent seed-block contrasts, nominal t intervals not multiple-comparison adjusted. Do not interpret as empirical or novel scientific finding: this policy mechanically requires signal and authorization, deliberately a mechanism test; alternative policies may infer hidden failures from other data. Single topology, fixed outage and limited random demand; no generalized optimality inference.

[Evidence](docs/experiments/2027-01-02_governance_factorial/): all run rows/cell summaries, contrasts/summary, manifest and seed-42 four-arm episode/audit sample. Full detailed 120-episode export produced locally and reproducible via CLI, not all committed to avoid repository bloat. Materialized source based on `a5bc4db6a38bafa7d1faedd088f314059abcca99` plus new code/config, no Git metadata (manifest revision null). Python 3.12.16, published SupplyNetPy 0.5.1, SimPy 4.1.2, NetworkX 3.7, PyYAML 6.0.5, NumPy 2.3.5, Matplotlib 3.11.2. 280 tests passed independently (11 additions for policy, matching, contrast arithmetic, validation, export and replay), workstation rerun pending.

Decision gate: before expanding to paper experiments, confirm Ann's exact structural conditions and theoretical constructs, intended outcomes, comparator policies, empirical calibration dataset and domain, and target topology/time scale. Further factors (approval delays, delegation, information latency, qualification) can then be selected a priori, with independent seed blocks, sensitivity analysis and out-of-sample evaluation. No real-data interpretation or assumed causal theory added.

## 5. Known limitations and interpretation of metrics

These are observations or open engineering questions, not established defects unless specifically confirmed.

- `inventory.on_hand`/log "on hand" appears to include outstanding orders; distinguish inventory position from physical `inventory.level`.
- `avg_available_inv` was zero in both early traces despite positive stock. Inspection of the v0.5.1 implementation confirms it only uses sites with recorded instantaneous inventory samples (`record_inv_levels=True`); prefer validated per-node time-weighted measurements.
- Aggregate available inventory combines unlike items; do not interpret raw inputs and finished units as interchangeable.
- Aggregate demand and cost-per-item can combine internal procurement, raw materials and external customer orders. For meaningful external service metrics, separate these flows.
- Manufacturing aggregate revenue (5300) minus external sales (100 x 30 = 3000) equals internal purchases (2300). Internal transfer accounting appears included in revenue and costs; reported profit is not automatically equivalent to consolidated accounting profit or cash flow.
- Inventory purchases are expensed in the observed reported metrics; terminal inventory and goods in transit need explicit accounting to avoid finite-horizon reward artifacts.
- SupplyNetPy 0.5.1 release notes identify a potentially double-counted destroyed-inventory cost addressed in later unreleased changes. Verify disruption semantics and cost accounting before using such metrics in evaluation.
- Initial synthetic 1,000-node benchmark completed; maximum scaling limit and enterprise-scale empirical fidelity remain unestablished. Timing excludes external solver/learning computation.
- Autonomous backend decisions must eventually be replaceable or constrained by an external controller; avoid allowing native policies to bypass authorized actions.

## 6. Architecture decisions and experiment design requirements

- Separate physical network configuration (nodes, links, products, capacities, BOMs) from empirical operating parameters (order arrivals, quantities, transport behavior). Use synthetic infrastructure for now; a topology dataset is an open input, not a blocker.
- Keep empirical-data adapters outside the simulator and never add private or unpublished datasets to this public repository.
- Keep environment, disruption generator, experimental controller, measurement/audit history and external decision interface separate.
- Design explicit observations and permitted operational actions, with simulation time controlled externally when needed.
- Record scenario inputs, random seeds, code/dependency revision, event histories and time-series outcomes. Identical disturbance schedules should be replayable across comparable decision policies. Later stochastic studies should control random streams, use replicated runs and report uncertainty.
- Initial validation uses simple hand-checkable deterministic scenarios; distinguish characterization of backend behavior from independent verification of physical or economic validity.
- Calculate research-facing metrics independently where native aggregate statistics do not have the required semantics. Do not build the desired research outcome into the environment or reward calculations.

## 7. Roadmap

- [x] Install dependencies in a clean Python environment and run smoke test.
- [x] Pin dependencies and record working environment.
- [x] Basic inventory characterization and manual conservation check.
- [x] Native manufacturing example, repeatability and manual BOM/product conservation.
- [x] Alternative supplier selection characterization.
- [x] Establish editable fork baseline; regression tests passed.
- [x] Controlled supplier failure, link failure, and simultaneous A-supplier failure; compare with no-disruption baseline and observe recovery (published 0.5.1 validated; workstation rerun pending).
- [ ] Automate production/material/transit conservation and independent economic accounting.
- [x] Implement version-1 deterministic network configuration loading and backend adapter.
- [x] Implement version-1 scenario loader and replayable explicit node/link disruption schedules.
- [x] Build a reference network with three suppliers, three factories, three warehouses and four retailers.
- [x] Characterize and implement direct factory-to-factory component flow; validate three-stage manufacturing.
- [x] Support intermediate-product warehousing and distinct stocked SKUs within grouped physical facilities.
- [ ] Model pooled storage, labor/transport capacity and other cross-SKU interactions where required; validate deeper industrial networks.
- [x] Implement seeded stochastic demand/lead-time distributions and verify independent stream replay.
- [x] Extend stochastic inputs to recurring disruption schedules, including common-cause events and explicit replay.
- [ ] Extend stochastic inputs to manufacturing/extraction times and partial capacity or conditional failure semantics.
- [x] Implement a replication runner for paired scenarios and uncertainty summaries.
- [x] Model pre-existing candidate supplier relationships with qualification/activation/deactivation and audited, scoped authorization; distinguish these from automatic failover.
- [x] Add deterministic approval routes with delays and escalation.
- [ ] Add dynamic physical topology, qualification criteria, and conditional/stochastic review if research requires them.
- [x] Independent customer-service time-series, outage exposure, recovery confirmation/censoring, and transport-charge measurement.
- [x] Paused external decision controller and replayable policy-driven experiment runs.
- [ ] Extend time-series inventory/conservation metrics.
- [x] Initial connected synthetic 50, 200 and 1,000-node benchmark (not a maximum capability claim).
- [ ] Benchmark larger/deeper topologies, multi-SKU density, longer horizons and more frequent controller steps.
- [ ] Build empirical calibration adapters after the input requirements and data provenance are confirmed.
- [x] Define framework-independent external observation/step API, scoped sourcing/replenishment requests and native-policy enable/disable at manual sites.
- [ ] Extend action space to explicit route allocation, budgets, production control and richer state/observation design.
- [ ] Integrate external optimization and learning only after environment validation.

## 8. Open questions

- Can factory sourcing be externally controlled by a policy rather than link ordering? Can an order be split?
- Native non-destructive disruptions leave existing shipments and in-progress manufacturing running; what semantics are needed for additional disruption types?
- Can external decisions be submitted without competing autonomous replenishment or production logic?
- Which per-node and per-link counters support full conservation and economic reconciliation?
- How should the adapter model shared facility resources, cross-SKU interactions and multiple production outputs? Direct factory-to-factory flows and grouped single-SKU inventory lanes now work; qualification/activation now works for existing links; dynamic physical topology and full incremental decision semantics remain open.
- What empirical data, infrastructure schema, measurement definitions and licenses will be available?
- No project license selected yet; preserve upstream license notices and choose the project's license before broader distribution.

## 9. Development log

| Date | Work and outcome |
|---|---|
| 2026-12-29 | Initialized project skeleton, smoke test and verified dependency versions; captured lock file. Implemented basic inventory, manufacturing and alternative sourcing experiments. Developer ran the tests and provided traces for manual reconciliation. |
| 2026-12-30 | Forked and cloned upstream SupplyNetPy at v0.5.1, installed editable checkout, developer reported all seven tests passing. Updated this living record with rationale and validation boundaries. |
| 2026-12-31 | Extracted the reusable alternative-sourcing network builder and added deterministic disruptions, phase snapshots and regression tests. Independent published-package run: 17 passed; both-supplier outage produces delayed lost sales after recovery. |
| 2026-12-31 | Implemented versioned YAML network loader, three synthetic fixtures, CLI and regression/validation tests; 35 passed independently. |
| 2026-12-31 | Implemented YAML scenario loader and one-shot native node/link schedules; 57 tests passed independently. |
| 2026-12-31 | Built 13-site/23-link network and three scenarios, added route/customer counters, validated failover and common-material cascade; 68 tests passed independently. |
| 2026-12-31 | Implemented direct multi-stage component manufacturing and dormant eligible reserve source, with physical balance tests; 76 passed independently. |
| 2026-12-31 | Added multi-SKU physical facility groups, typed component warehouse routing and facility/SKU-level outages; 93 tests passed independently. |
| 2026-12-31 | Implemented independent seeded demand/transport streams, distribution validation and paired stochastic reference scenarios; 116 tests passed independently. |

| 2026-12-31 | Added experiment YAML, paired replications, uncertainty/CSV exports and reproducibility manifest. Verified 60 runs/30 matched pairs and 133 passing tests independently. |

| 2026-12-31 | Implemented seeded recurring and grouped disruptions, pre-realized schedules, explicit replay, paired schedule checks and outage audit export; 148 tests passed and 30-pair example completed independently. |

| 2026-12-31 | Added link-scoped sourcing authorization/state machine, scripted/live requests and decision audit exports. Verified deterministic matched authority contrast and 165 passing tests independently. |

| 2026-12-31 | Added independent customer/transport observation, corrected offered-demand denominator and pairing, exported resilience cohort series and censored recovery metrics; 183 tests passed and reference 30-pair experiment rerun independently. |

| 2026-12-31 | Added external API v1 with scoped quantity decisions, native-policy isolation, callback-driven paired experiment and exact action replay; 208 tests passed independently. |

| 2026-12-31 | Added connected synthetic network generator and stepped scaling benchmark. Completed 18 repeated 50/200/1,000-site runs and one separate 1,000-site heap profile; documented raw evidence, 218 tests passed independently. |

| 2027-01-02 | Workstation baseline 218 passed in 6.82 s. Added three-arm authority comparison, raw evidence and three regression tests (221 passing independently). |

| 2027-01-02 | Implemented event-driven approval and escalation routes, logged request statuses/latency and matched review comparison; 237 tests independently passed. |

| 2027-01-02 | Added bounded emergency delegation/revocation, expiry and scoped audit; matched three governance arms, 255 tests passed independently. |

| 2027-01-02 | Added opt-in actor-specific live information grants, scoped masks/audits and evaluator-only full metrics; 269 tests passed independently. |

| 2027-01-02 | Added matched 2×2 authority × visibility factorial pilot, validated 120 runs/30 seed blocks and 280 tests; documented nominal per-block contrasts and retained evidence. |

Maintenance: append dated entries as experiments are implemented and executed; record whether each result is proposed, manually reconciled, or verified by a passing test. Keep publication-sensitive research materials in a separate private location.
