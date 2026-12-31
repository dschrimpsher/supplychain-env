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
- `products`: manufacturing cost/time, batch size, sale price, and `bill_of_materials` mapping material IDs to required quantities per finished unit.
- `nodes`: ordered descriptions of finite suppliers, infinite suppliers, factories and retailers. Inventory sites specify capacity, initial inventory, costs and, where applicable, native `ss` replenishment thresholds.
- `links`: ordered directed connections, cost per shipment/order and constant lead time. **Link order matters** for native factory sourcing.
- `demands`: customer streams with target node, constant interarrival time and order quantity.

See the [example configurations](configs/) for exact field names and supported settings. IDs must be unique across nodes, links and demand streams; material and product IDs are unique within their own sections. All time quantities must use the same unit. The current loader supports deterministic inputs only; separate disruption schedules, empirical inputs, additional node types, stochastic distributions and external decisions remain future work. The existing Python experiments remain independent regression controls.

See [PROJECT_NOTES.md](PROJECT_NOTES.md) for the roadmap.
