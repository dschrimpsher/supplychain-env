# Project notes

## Status — 2026-12-29

Initial repository scaffold. Installation and smoke test passed on Linux with Python 3.12.3, SupplyNetPy 0.5.1 and pytest 9.2.0. No simulation dynamics or performance benchmarks have been validated yet.

## Scope and decisions

- Build the environment first, independent of RL, governance and MILP.
- Evaluate SupplyNetPy before implementing a custom discrete-event engine.
- Keep backend-specific APIs behind a future adapter.
- Use configuration-driven networks and reproducible experiments.
- Keep unpublished research and empirical data out of this public repository.
- No license selected yet. SupplyNetPy and pytest are pinned to the verified versions; remaining dependencies and transitive versions are not locked yet.

## Roadmap

- [x] Install dependencies in a clean Python environment and run smoke test.
- [ ] Reproduce a documented SupplyNetPy manufacturing example.
- [ ] Validate material conservation, cost accounting and deterministic replay.
- [ ] Implement configuration loading and a backend adapter.
- [ ] Build a reference network with three suppliers, three factories, three warehouses and four retailers.
- [ ] Add controlled disruptions and time-series metrics.
- [ ] Benchmark 50, 200 and 1,000-node networks; these are targets, not established capabilities.
- [ ] Define external observation and action interfaces.
- [ ] Integrate external optimization and learning only after environment validation.

## Open questions

Backend support for external control, multi-product manufacturing, runtime disruption semantics and scalability needs verification. Determine empirical data schema and licensing before publication.
