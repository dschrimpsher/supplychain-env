"""Explicit observation allowlists for actor-specific information experiments.

Static topology remains public. Visibility is an experimental information
boundary, not a security sandbox; action outcomes can disclose consequences.
"""
from copy import deepcopy

from scsim.config_validation import ConfigError, fields


ENTITY_FIELDS = {
    "nodes": {"sku", "status", "capacity", "inventory_position", "pending_orders",
              "inbound_queued_units", "inbound_outstanding_units", "inbound_in_transit_units",
              "dropped_units", "inventory", "orders_received", "production", "raw_inventory",
              "production_in_progress", "blocked", "disruptions", "disrupted_time",
              "replenishment_mode"},
    "links": {"status", "disruptions", "disrupted_time", "orders_placed", "fulfillment_received",
              "backorders", "source", "sink", "can_take_order"},
    "demands": {"demand_placed", "fulfillment_received"},
}


def _list(value, permitted, context):
    if not isinstance(value, list) or any(not isinstance(v, str) or v not in permitted for v in value):
        raise ConfigError(f"{context}: expected list of permitted identifiers/fields")
    if len(set(value)) != len(value):
        raise ConfigError(f"{context}: duplicate entry")


def validate_visibility(config, network, sourcing):
    fields(config, ("actors",), "visibility")
    actors = config["actors"]
    if not isinstance(actors, dict):
        raise ConfigError("visibility.actors: expected mapping")
    for actor, scope in actors.items():
        if not isinstance(actor, str) or not actor.strip():
            raise ConfigError("visibility.actors: expected nonempty actor")
        fields(scope, (), "visibility.actor", (*ENTITY_FIELDS, "governance_links", "customer_service"))
        for group, allowed_fields in ENTITY_FIELDS.items():
            entries = scope.get(group, {})
            if not isinstance(entries, dict):
                raise ConfigError(f"visibility.{group}: expected entity to field-list mapping")
            ids = {entity["id"] for entity in network[group]}
            for key, selected in entries.items():
                if key not in ids:
                    raise ConfigError(f"visibility.{group}: unknown entity {key!r}")
                _list(selected, allowed_fields, f"visibility.{group}.{key}")
        _list(scope.get("governance_links", []), set(sourcing.get("relationships", {})),
              "visibility.governance_links")
        if type(scope.get("customer_service", False)) is not bool:
            raise ConfigError("visibility.customer_service: expected boolean")


class ActorView:
    """One actor's view of current state; all missing grants deny disclosure."""

    def __init__(self, config, actor):
        self.actor = actor
        self.scope = deepcopy(config["actors"].get(actor, {}))

    @property
    def customer_service(self):
        return self.scope.get("customer_service", False)

    def outcome(self, row):
        """Own acknowledgments, without unrelated native counters or global sequence IDs."""
        return {k: deepcopy(v) for k, v in row.items()
                if k not in ("physical_available", "can_take_order", "orders_placed", "sequence")}

    def external_rows(self, rows):
        return [dict(deepcopy(row), outcome=self.outcome(row["outcome"])) for row in rows]

    def project(self, state, controller):
        result = dict(state)
        for group in ENTITY_FIELDS:
            result[group] = {key: {f: deepcopy(state[group][key][f]) for f in selected}
                             for key, selected in self.scope.get(group, {}).items()}
        # Facility snapshots embed lane snapshots, so never pass them wholesale.
        result["facilities"] = {}
        if not self.customer_service:
            result.pop("customer_service", None)
        if controller:
            raw = state["sourcing"]
            result["sourcing"] = {
                "relationships": {link: {"state": raw["relationships"][link]["state"]}
                                  for link in self.scope.get("governance_links", [])},
            }
            own_rows = [row for row in controller.audit if row["actor"] == self.actor]
            result["sourcing"].update(accepted_actions=sum(r["accepted"] for r in own_rows),
                                      denied_actions=sum(not r["accepted"] for r in own_rows))
            if "approvals" in raw:
                result["sourcing"]["approvals"] = {"requests": [
                    {k: deepcopy(v) for k, v in r.items() if k != "sourcing_sequence"}
                    for r in raw["approvals"]["requests"] if r["requester"] == self.actor]}
            if "delegation" in raw:
                result["sourcing"]["delegation"] = {"instances": [
                    deepcopy(r) for r in raw["delegation"]["instances"]
                    if self.actor in (r["grantor"], r["grantee"])]}
        result["visibility_mode"] = "actor_scoped"
        return deepcopy(result)

    def audit(self, external, controller):
        """Restricted actor's own actions/requests; full history is evaluator-only."""
        result = {"external_actions": self.external_rows(external), "sourcing_actions": []}
        if not controller:
            return result
        result["sourcing_actions"] = [self.outcome(row) for row in controller.audit
                                      if row["actor"] == self.actor]
        if controller.has_approval_routes or controller.approvals.audit:
            ids = {r["request_id"] for r in controller.approvals.snapshot()["requests"]
                   if r["requester"] == self.actor}
            result["approval_actions"] = [
                {k: deepcopy(v) for k, v in row.items() if k not in ("sequence", "sourcing_sequence")}
                for row in controller.approvals.audit
                if row["request_id"] in ids or row.get("requester") == self.actor]
        if controller.delegation:
            ids = {r["instance"] for r in controller.delegation.snapshot()["instances"]
                   if self.actor in (r["grantor"], r["grantee"])}
            result["delegation_actions"] = [
                self.outcome(row) for row in controller.delegation.audit
                if row["instance"] in ids or row["actor"] == self.actor]
        return result
