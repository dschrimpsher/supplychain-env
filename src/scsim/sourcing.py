"""Buyer–supplier relationship authority, separate from physical availability."""
from copy import deepcopy

from scsim.approvals import ApprovalWorkflow, validate_routes
from scsim.delegation import DelegationController, validate_delegation
from scsim.config_validation import ConfigError, fields, number


TRANSITIONS = {
    "qualify": ("unqualified", "qualified"),
    "activate": ("qualified", "active"),
    "deactivate": ("active", "qualified"),
    "disqualify": ("qualified", "unqualified"),
}
STATES = {"unqualified", "qualified", "active"}


def _text(value, context):
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{context}: expected nonempty string")


def validate_sourcing(config, link_ids, horizon):
    """Validate the policy structure, not the eventual decisions' legality."""
    fields(config, ("relationships", "authorities"), "sourcing", ("actions", "approval_routes", "delegation"))
    relationships = config["relationships"]
    if not isinstance(relationships, dict) or not relationships:
        raise ConfigError("sourcing.relationships: expected nonempty mapping")
    for link, state in relationships.items():
        if not isinstance(link, str) or link not in link_ids:
            raise ConfigError(f"sourcing.relationships: unknown link {link!r}")
        if not isinstance(state, str) or state not in STATES:
            raise ConfigError("sourcing.relationships: expected unqualified, qualified or active")
    authorities = config["authorities"]
    if not isinstance(authorities, dict):
        raise ConfigError("sourcing.authorities: expected mapping")
    for actor, scope in authorities.items():
        _text(actor, "sourcing.authorities actor")
        if not isinstance(scope, dict):
            raise ConfigError("sourcing.authorities: expected per-actor link mapping")
        for link, actions in scope.items():
            if link not in relationships:
                raise ConfigError(f"sourcing.authorities: unmanaged link {link!r}")
            if not isinstance(actions, list) or any(
                    not isinstance(a, str) or a not in TRANSITIONS for a in actions):
                raise ConfigError("sourcing.authorities: expected action list")
            if len(set(actions)) != len(actions):
                raise ConfigError("sourcing.authorities: duplicate action")
    validate_routes(config.get("approval_routes", []), authorities, relationships, TRANSITIONS)
    if "delegation" in config:
        validate_delegation(config["delegation"], authorities, relationships, TRANSITIONS, horizon)
    actions = config.get("actions", [])
    if not isinstance(actions, list):
        raise ConfigError("sourcing.actions: expected list")
    for request in actions:
        fields(request, ("at", "actor", "link", "action"), "sourcing.action", ("mode",))
        if request.get("mode", "direct") not in ("direct", "approval"):
            raise ConfigError("sourcing.action.mode: expected direct or approval")
        number(request["at"], "sourcing.action.at")
        if request["at"] >= horizon:
            raise ConfigError("sourcing.action.at: must precede horizon")
        for key in ("actor", "link", "action"):
            _text(request[key], f"sourcing.action.{key}")
        if request["action"] not in TRANSITIONS:
            raise ConfigError("sourcing.action.action: unknown action")
        # Unknown actors/links and invalid transitions are denied and audited
        # when attempted, rather than silently filtered out by the loader.


class SourcingController:
    """In-process authority gate and decision log for pre-existing links.

    The native link remains attached to its buyer: this preserves BOM checks,
    in-flight orders and physical disruption processes. Only admission of new
    native orders is gated. Actors are simulation identities, not authentication.
    """

    def __init__(self, network, config, horizon):
        validate_sourcing(config, set(network["links"]), horizon)
        self._network = network
        self._env = network["env"]
        self._horizon = horizon
        self._states = deepcopy(config["relationships"])
        self._authorities = deepcopy(config["authorities"])
        self._audit = []
        self._physical = {}
        self.delegation = DelegationController(self._env, horizon, config["delegation"]) if "delegation" in config else None
        self.approvals = ApprovalWorkflow(self._env, horizon, config.get("approval_routes", []), self.apply)
        self.has_approval_routes = bool(config.get("approval_routes"))
        for key in self._states:
            link = network["links"][key]
            self._physical[key] = link.can_take_order
            # Bind each link ID independently. No global monkeypatch or status
            # edits: native recovery cannot override the authority gate.
            link.can_take_order = self._guard(key)

    def _guard(self, key):
        def can_take_order():
            return self._states[key] == "active" and self._physical[key]()
        return can_take_order

    def apply(self, actor, link, action):
        """Attempt one action at the current simulation time; return an audit row."""
        for key, value in (("actor", actor), ("link", link), ("action", action)):
            _text(value, f"sourcing.action.{key}")
        before = self._states.get(link)
        after = before
        if self._env.now >= self._horizon:
            reason = "outside_horizon"
        elif link not in self._states:
            reason = "unmanaged_relationship"
        elif action not in TRANSITIONS:
            reason = "unknown_action"
        elif action not in self.effective_actions(actor, link):
            reason = "not_authorized"
        elif before != TRANSITIONS[action][0]:
            reason = "invalid_transition"
        else:
            after = TRANSITIONS[action][1]
            self._states[link] = after
            reason = "accepted"
            if after == "active":
                # Like a physical recovery, wake a buyer that was blocked.
                self._network["links"][link].sink.wake_replenishment()
        native = self._network["links"].get(link)
        row = {
            "sequence": len(self._audit) + 1, "time": self._env.now,
            "actor": actor, "link": link, "action": action,
            "before": before, "after": after,
            "accepted": reason == "accepted", "reason": reason,
            "orders_placed": list(native.stats.demand_placed) if native is not None else None,
            "physical_available": self._physical[link]() if link in self._physical else None,
            "can_take_order": native.can_take_order() if native is not None else None,
        }
        if self.delegation is not None:
            instances = self.delegation.active_instances(actor, link, action)
            base = action in self._authorities.get(actor, {}).get(link, [])
            row.update(authority_source="base" if base else "delegated" if instances else None,
                       delegation_instances=instances)
        self._audit.append(row)
        return deepcopy(row)

    def effective_actions(self, actor, link):
        base = self._authorities.get(actor, {}).get(link, [])
        delegated = self.delegation.actions(actor, link) if self.delegation else set()
        return list(base) + sorted(delegated - set(base))

    def available_actions(self, actor):
        """Authorized transitions in the current state, independent of outages."""
        if self._env.now >= self._horizon:
            return []
        return [{"link": key, "action": action}
                for key, state in sorted(self._states.items())
                for action in self.effective_actions(actor, key)
                if TRANSITIONS[action][0] == state]

    @property
    def audit(self):
        return deepcopy(self._audit)

    def snapshot(self):
        return {
            "relationships": {
                key: {"state": state,
                      "physical_available": self._physical[key](),
                      "can_take_order": self._network["links"][key].can_take_order()}
                for key, state in sorted(self._states.items())
            },
            "accepted_actions": sum(row["accepted"] for row in self._audit),
            "denied_actions": sum(not row["accepted"] for row in self._audit),
            **({"delegation": self.delegation.snapshot()} if self.delegation is not None else {}),
            **({"approvals": self.approvals.snapshot()} if self.has_approval_routes or self.approvals.audit else {}),
        }

    def request_approval(self, actor, link, action):
        """Submit a scoped approval request; acceptance means queued, not approved."""
        for key, value in (("actor", actor), ("link", link), ("action", action)):
            _text(value, f"approval.request.{key}")
        return self.approvals.submit(actor, link, action)

    def _submit_script(self, row):
        if "operation" in row:
            self.delegation.apply(row["actor"], row["grant"], row["operation"], row.get("duration"))
            return
        handler = self.request_approval if row.get("mode") == "approval" else self.apply
        handler(row["actor"], row["link"], row["action"])

    def schedule(self, actions, delegation_events=()):
        """Merge scripts; grant/revoke events precede sourcing at equal times."""
        ordered = sorted(deepcopy(list(delegation_events) + list(actions)), key=lambda row: row["at"])
        # Explicit time-zero requests precede native initialization.
        while ordered and ordered[0]["at"] == 0:
            row = ordered.pop(0)
            self._submit_script(row)

        def process():
            for row in ordered:
                if row["at"] > self._env.now:
                    yield self._env.timeout(row["at"] - self._env.now)
                self._submit_script(row)

        if ordered:
            self._env.process(process())
