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

The initial smoke test checks whether SupplyNetPy imports. A working manufacturing model is the next milestone; this scaffold does not yet implement supply chain dynamics.

See [PROJECT_NOTES.md](PROJECT_NOTES.md) for the roadmap.
