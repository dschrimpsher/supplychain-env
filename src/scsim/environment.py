"""Paused, algorithm-neutral decision API for the SupplyNetPy-backed testbed."""
from copy import deepcopy
from pathlib import Path
from importlib.metadata import PackageNotFoundError, version
import platform

import SupplyNetPy.Components as scm

from scsim.visibility import ActorView
from scsim.delegation import validate_request as validate_delegation_request
from scsim.config_validation import ConfigError, fields, number, validate_seed
from scsim.resilience import make_report, measurement_settings
from scsim.scenario_config import Scenario, build_scenario, load_scenario, snapshot, validate_scenario


def _string(value, context):
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{context}: expected nonempty string")


class SupplyChainEnv:
    """A single episode with explicit decision boundaries.

    The actor is fixed at construction; action requests cannot claim another
    actor. This is a trusted research API, not an authentication sandbox.
    Native policies remain enabled except for explicitly manual sites.
    """

    def __init__(self, scenario, *, actor="planner", measurement=None,
                 run_scripted_actions=False, logging=False):
        if isinstance(scenario, (str, Path)):
            scenario = load_scenario(scenario)
        if not isinstance(scenario, Scenario):
            raise ConfigError("scenario: expected Scenario or YAML path")
        _string(actor, "actor")
        if type(run_scripted_actions) is not bool or type(logging) is not bool:
            raise ConfigError("run_scripted_actions and logging: expected booleans")
        validate_scenario(scenario)
        self._template = deepcopy(scenario)
        self._actor = actor
        self._view = ActorView(scenario.definition["visibility"], actor) if "visibility" in scenario.definition else None
        self._horizon = scenario.definition["simulation"]["duration"]
        number(self._horizon, "simulation.duration", True)
        self._measurement = measurement_settings(measurement, self._horizon)
        self._run_scripted_actions = run_scripted_actions
        self._logging = logging
        self._network = None
        self._scenario = None
        self._audit = []
        self._batches = []
        self._result = None
        self._failed = False

    def _require_reset(self):
        if self._network is None:
            raise RuntimeError("Call reset() before using the environment")
        if self._failed:
            raise RuntimeError("Episode failed; reset() before continuing")

    @property
    def time(self):
        self._require_reset()
        return self._network["env"].now

    @property
    def done(self):
        return self.time >= self._horizon

    @property
    def actor(self):
        return self._actor

    def reset(self, seed=None):
        """Discard prior state, build a fresh episode and return initial observation."""
        if seed is not None:
            validate_seed(seed)
        scenario = deepcopy(self._template)
        if seed is not None:
            scenario.definition["simulation"]["seed"] = seed
        if not self._run_scripted_actions and "sourcing" in scenario.definition:
            scenario.definition["sourcing"].pop("actions", None)
            scenario.definition["sourcing"].get("delegation", {}).pop("events", None)
        network = build_scenario(scenario)
        self._network, self._scenario = network, scenario
        self._audit, self._batches, self._result = [], [], None
        self._failed = False
        return self.observe()

    def describe(self):
        """Public static physical topology and this actor's control scope."""
        definition = self._template.definition
        operations = definition.get("operations", {})
        sourcing = definition.get("sourcing", {})
        return deepcopy({
            "schema_version": 1, "scenario": definition["name"], "actor": self.actor,
            "horizon": self._horizon,
            "topology": {key: self._template.network.get(key, []) for key in
                         ("nodes", "links", "demands", "materials", "products", "facilities")},
            "manual_nodes": operations.get("manual_nodes", []),
            "replenishment_authority": operations.get("authorities", {}).get(self.actor, {}),
            "sourcing_authority": sourcing.get("authorities", {}).get(self.actor, {}),
            **({"visibility_mode": "actor_scoped", "visibility": self._view.scope} if self._view else {}),
        })

    def available_actions(self):
        """Global feasibility mask or scoped authorization-only mask."""
        self._require_reset()
        if self.done:
            controller = self._network.get("sourcing_controller")
            return {"sourcing": [], "replenish": [],
                    **({"approval": []} if controller and controller.has_approval_routes else {}),
                    **({"delegation": []} if controller and controller.delegation else {})}
        controller = self._network.get("sourcing_controller")
        if self._view and controller:
            sourcing = [{"link": link, "action": action}
                        for link in sorted(controller.snapshot()["relationships"])
                        for action in controller.effective_actions(self.actor, link)]
        else:
            sourcing = controller.available_actions(self.actor) if controller else []
        operations = self._scenario.definition.get("operations", {})
        scope = operations.get("authorities", {}).get(self.actor, {})
        replenish = []
        for key, grant in sorted(scope.items()):
            if self._view:
                replenish.append({"node": key, "max_quantity": grant["max_quantity"]})
                continue
            node = self._network["nodes"][key]
            cap = min(grant["max_quantity"], max(0, node.inventory.capacity - node.position()))
            can_order = node.node_status == "active" and node.can_place_order() and cap > 0
            replenish.append({"node": key, "max_quantity": cap if can_order else 0,
                              "can_order": bool(can_order)})
        return {"sourcing": sourcing, "replenish": replenish,
                **({"approval": controller.approvals.available(self.actor)}
                   if controller and controller.has_approval_routes else {}),
                **({"delegation": controller.delegation.available(self.actor)}
                   if controller and controller.delegation else {})}

    def observe(self):
        """Current state only; no root seed, future outage windows or RNG state."""
        self._require_reset()
        state = snapshot(self._network, include_summary=False, include_random_streams=False)
        for key, link in self._network["links"].items():
            state["links"][key].update(source=link.source.ID, sink=link.sink.ID,
                                       can_take_order=link.can_take_order())
        manual = set(self._scenario.definition.get("operations", {}).get("manual_nodes", []))
        for key, node in self._network["nodes"].items():
            state["nodes"][key]["replenishment_mode"] = "external" if key in manual else (
                "native" if getattr(node, "replenishment_policy", None) is not None else "none")
        state.update(schema_version=1, horizon=self._horizon, done=self.done, actor=self.actor,
                     available_actions=self.available_actions(),
                     customer_service=self._network["customer_ledger"].live_metrics())
        return self._view.project(state, self._network.get("sourcing_controller")) if self._view else deepcopy(state)

    def get_metrics(self):
        """Global live totals, or explicitly granted live totals in scoped mode."""
        self._require_reset()
        result = self._full_metrics()
        if self._view:
            if not self._view.customer_service:
                result["live"] = {}
            result["resilience"] = None
        return result

    def _full_metrics(self):
        live = self._network["customer_ledger"].live_metrics()
        return deepcopy({"time": self.time, "complete": self.done, "live": live,
                         "resilience": self._result if self.done else None})

    def get_audit(self):
        """Copied past audit; scoped actors see only their own actions/requests."""
        self._require_reset()
        controller = self._network.get("sourcing_controller")
        if self._view:
            return self._view.audit(self._audit, controller)
        return self._full_audit()

    def _full_audit(self):
        controller = self._network.get("sourcing_controller")
        return {"external_actions": deepcopy(self._audit),
                "sourcing_actions": controller.audit if controller else [],
                **({"delegation_actions": controller.delegation.audit} if controller and controller.delegation else {}),
                **({"approval_actions": controller.approvals.audit} if controller and
                   (controller.has_approval_routes or controller.approvals.audit) else {})}

    def _validate_batch(self, actions, duration):
        number(duration, "step.duration", True)
        if not isinstance(actions, list):
            raise ConfigError("step.actions: expected list")
        saw_replenish = False
        ordered_nodes = set()
        for request in actions:
            if not isinstance(request, dict) or any(not isinstance(k, str) for k in request):
                raise ConfigError("step.action: expected mapping")
            kind = request.get("type")
            if kind in ("sourcing", "approval"):
                fields(request, ("type", "link", "action"), "step.sourcing")
                _string(request["link"], "step.sourcing.link")
                _string(request["action"], "step.sourcing.action")
                if saw_replenish:
                    raise ConfigError("step.actions: sourcing requests must precede replenishment")
            elif kind == "delegation":
                validate_delegation_request({k: v for k, v in request.items() if k != "type"})
                if saw_replenish:
                    raise ConfigError("step.actions: delegation requests must precede replenishment")
            elif kind == "replenish":
                fields(request, ("type", "node", "quantity"), "step.replenish")
                _string(request["node"], "step.replenish.node")
                number(request["quantity"], "step.replenish.quantity", True)
                if request["node"] in ordered_nodes:
                    raise ConfigError("step.actions: at most one replenishment request per site per step")
                ordered_nodes.add(request["node"])
                saw_replenish = True
            else:
                raise ConfigError("step.action.type: expected sourcing, approval, delegation or replenish")
        end = min(self._horizon, self.time + duration)
        if end <= self.time:
            raise ConfigError("step.duration: does not advance the simulation clock")
        return end

    def _replenish(self, request):
        key, quantity = request["node"], request["quantity"]
        operations = self._scenario.definition.get("operations", {})
        manual = operations.get("manual_nodes", [])
        grant = operations.get("authorities", {}).get(self.actor, {}).get(key)
        node = self._network["nodes"].get(key)
        if key not in manual:
            reason = "not_manually_controlled"
        elif grant is None:
            reason = "not_authorized"
        elif quantity > grant["max_quantity"]:
            reason = "authority_quantity_limit"
        elif node.node_status != "active":
            reason = "site_disrupted"
        elif quantity > max(0, node.inventory.capacity - node.position()):
            reason = "capacity_limit"
        elif not node.can_place_order():
            reason = "no_eligible_supplier"
        else:
            # Native selection/BOM, physical flow, and capacity checks still
            # apply when this queued request actually runs at this timestamp.
            node.place_order(quantity)
            reason = "submitted"
        return {"accepted": reason == "submitted", "reason": reason,
                "submitted_quantity": quantity if reason == "submitted" else 0}

    def step(self, actions, duration):
        """Apply requests then advance to min(now + duration, horizon).

        Shape errors reject the entire batch before side effects. Domain
        denials are audited and time advances. Requests are not transactions
        and successful submission is not a guaranteed native fulfillment.
        """
        self._require_reset()
        if self.done:
            raise RuntimeError("Episode is complete; call reset()")
        end = self._validate_batch(actions, duration)
        start = self.time
        before = self._network["customer_ledger"].live_metrics()
        attempts = []
        # Simulator failure may leave a partial event history. Fail closed;
        # force reset rather than allowing subsequent control on corrupted state.
        try:
            for request in actions:
                if request["type"] in ("sourcing", "approval"):
                    controller = self._network.get("sourcing_controller")
                    if controller:
                        handler = controller.request_approval if request["type"] == "approval" else controller.apply
                        outcome = handler(self.actor, request["link"], request["action"])
                    else:
                        outcome = {"accepted": False, "reason": "unmanaged_relationship"}
                elif request["type"] == "delegation":
                    controller = self._network.get("sourcing_controller")
                    outcome = (controller.delegation.apply(self.actor, request["grant"], request["operation"], request.get("duration"))
                               if controller and controller.delegation else {"accepted": False, "reason": "no_delegation"})
                else:
                    outcome = self._replenish(request)
                row = {"sequence": len(self._audit) + 1, "time": start,
                       "actor": self.actor, "request": deepcopy(request),
                       "accepted": outcome["accepted"], "reason": outcome["reason"],
                       "outcome": deepcopy(outcome)}
                self._audit.append(row)
                attempts.append(row)
            scm.simulate_sc_net(self._network, sim_time=end, logging=self._logging)
            if self.done:
                self._result = make_report(self._network, self._horizon, self._measurement)
        except Exception:
            self._failed = True
            raise
        after = self._network["customer_ledger"].live_metrics()
        # Deltas are realized event counts, not arrival-cohort fill ratios:
        # a delivered order may have originated in an earlier step.
        delta = {key: after[key] - before[key] for key in (
            "customer_demand_units", "customer_fulfilled_units",
            "customer_rejected_disrupted_units", "resilience_transport_order_cost")}
        self._batches.append({"start": start, "end": end, "requested_duration": duration,
                              "actions": deepcopy(actions)})
        if self._view:
            attempts = self._view.external_rows(attempts)
            if not self._view.customer_service:
                delta = {}
        return deepcopy({"start": start, "end": end, "elapsed": end - start,
                         "done": self.done, "actions": attempts, "delta": delta,
                         "observation": self.observe()})

    def _completed_result(self):
        """Internal experiment adapter; never passed to a decision policy."""
        self._require_reset()
        if not self.done:
            raise RuntimeError("Episode is incomplete")
        network = self._network
        network["scenario_snapshots"] = {"final": snapshot(network)}
        network["scenario_name"] = self._scenario.definition["name"]
        network["scenario_seed"] = network["random_seed"]
        controller = network.get("sourcing_controller")
        network["sourcing_audit"] = controller.audit if controller else []
        network["external_action_audit"] = deepcopy(self._audit)
        network["resilience"] = self._result
        return network

    def episode_record(self):
        """Evaluator-only replay artifact, available only after the episode ends."""
        self._require_reset()
        if not self.done:
            raise RuntimeError("Episode record is available only after completion")
        packages = {}
        for name in ("SupplyNetPy", "simpy", "networkx", "PyYAML", "numpy", "supplychain-env"):
            try:
                packages[name] = version(name)
            except PackageNotFoundError:
                packages[name] = None
        return deepcopy({
            "schema_version": 1, "actor": self.actor,
            "python": platform.python_version(), "packages": packages,
            "scenario": self._scenario.definition, "network": self._scenario.network,
            "seed": self._network["random_seed"], "measurement": self._measurement,
            "run_scripted_actions": self._run_scripted_actions,
            "realized_disruptions": self._network["scenario_disruptions"],
            "decision_batches": self._batches, "audit": self._full_audit(),
            "final_observation": self.observe(), "metrics": self._full_metrics(),
        })


def drive_policy(env, policy, decision_interval):
    """Advance an already-reset environment with a callable observation -> actions."""
    number(decision_interval, "decision_interval", True)
    if not callable(policy):
        raise ConfigError("policy: expected callable")
    observation = env.observe()
    while not env.done:
        actions = policy(observation)
        observation = env.step(actions, decision_interval)["observation"]
    return env.episode_record()


def run_policy(scenario, policy, *, decision_interval, seed=None, actor="planner",
               measurement=None, run_scripted_actions=False):
    """Convenience driver returning a JSON-serializable completed episode record."""
    env = SupplyChainEnv(scenario, actor=actor, measurement=measurement,
                         run_scripted_actions=run_scripted_actions)
    env.reset(seed)
    return drive_policy(env, policy, decision_interval)


def replay_episode(record):
    """Re-execute a completed episode from its recorded inputs and decisions."""
    if type(record.get("schema_version")) is not int or record["schema_version"] != 1:
        raise ConfigError("Unsupported episode record schema_version")
    scenario = Scenario(deepcopy(record["scenario"]), deepcopy(record["network"]))
    env = SupplyChainEnv(scenario, actor=record["actor"], measurement=record["measurement"],
                         run_scripted_actions=record["run_scripted_actions"])
    env.reset(record["seed"])
    for batch in record["decision_batches"]:
        env.step(deepcopy(batch["actions"]), batch["requested_duration"])
    if not env.done:
        raise ConfigError("Episode record does not reach the horizon")
    result = env.episode_record()
    for key in ("realized_disruptions", "audit", "final_observation", "metrics", "decision_batches"):
        if result[key] != record[key]:
            raise ConfigError(f"Episode replay mismatch: {key}")
    return result
