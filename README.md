# Supply Chain Environment

A headless, configurable supply chain simulation testbed for reproducible research. The environment is independent of learning algorithms, governance policies and optimization solvers.

## Quick start

Requires Python 3.11 or newer (3.11 recommended for initial dependency evaluation).

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev]'
python -m scsim
pytest
```

The initial smoke test checks whether SupplyNetPy imports. A working manufacturing model is the next milestone; this scaffold does not yet implement supply chain dynamics.

See [PROJECT_NOTES.md](PROJECT_NOTES.md) for the roadmap.
