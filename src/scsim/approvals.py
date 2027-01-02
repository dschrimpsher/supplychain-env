"""Deterministic, relationship-scoped approval and escalation processes."""
from copy import deepcopy

from scsim.config_validation import ConfigError, fields, number


def validate_routes(routes, authorities, relationships, transitions):
    """Validate ordered routes; no requester can pick their own approver."""
    if not isinstance(routes, list):
        raise ConfigError("sourcing.approval_routes: expected list")
    keys = set()
    for route in routes:
        fields(route, ("requester", "link", "action", "stages"), "approval.route")
        requester, link, action = (route[k] for k in ("requester", "link", "action"))
        if any(not isinstance(x, str) or not x.strip() for x in (requester, link, action)):
            raise ConfigError("approval.route: requester, link and action must be nonempty strings")
        if requester not in authorities or link not in relationships or action not in transitions:
            raise ConfigError("approval.route: unknown requester, managed link or action")
        key = (requester, link, action)
        if key in keys:
            raise ConfigError("approval.route: duplicate requester/link/action")
        keys.add(key)
        stages = route["stages"]
        if not isinstance(stages, list) or not stages:
            raise ConfigError("approval.route.stages: expected nonempty list")
        for i, stage in enumerate(stages):
            fields(stage, ("reviewer", "delay", "decision"), "approval.stage")
            reviewer = stage["reviewer"]
            if not isinstance(reviewer, str) or reviewer not in authorities:
                raise ConfigError("approval.stage: unknown reviewer")
            number(stage["delay"], "approval.stage.delay")
            if stage["decision"] not in (("approve", "reject") if i == len(stages) - 1 else ("escalate",)):
                raise ConfigError("approval.stage: intermediate stage must escalate; final stage must approve or reject")
            if stage["decision"] == "approve" and action not in authorities[reviewer].get(link, []):
                raise ConfigError("approval.stage: approving reviewer lacks action authority")


class ApprovalWorkflow:
    """Queue requests; evaluate configured stages in simulation time.

    A terminal approval attempts the native sourcing state transition under
    the configured reviewer's authority, never the requester's. Pending
    requests can remain unresolved at the exclusive simulation horizon.
    """

    def __init__(self, env, horizon, routes, execute):
        self._env, self._horizon, self._execute = env, horizon, execute
        self._routes = {(r["requester"], r["link"], r["action"]): deepcopy(r["stages"])
                        for r in routes}
        self._requests = {}
        self._pending = set()
        self._audit = []

    def _event(self, request_id, event, **details):
        row = {"sequence": len(self._audit) + 1, "time": self._env.now,
               "request_id": request_id, "event": event, **details}
        self._audit.append(row)
        return deepcopy(row)

    def submit(self, requester, link, action):
        key = (requester, link, action)
        if self._env.now >= self._horizon:
            reason = "outside_horizon"
        elif key not in self._routes:
            reason = "no_approval_route"
        elif key in self._pending:
            reason = "duplicate_pending_request"
        else:
            request_id = len(self._requests) + 1
            record = {"request_id": request_id, "requester": requester, "link": link,
                      "action": action, "submitted_at": self._env.now, "status": "pending",
                      "resolved_at": None, "reviewer": None, "sourcing_sequence": None}
            self._requests[request_id] = record
            self._pending.add(key)
            self._event(request_id, "submitted", requester=requester, link=link, action=action)
            self._env.process(self._review(request_id, key))
            return {"accepted": True, "reason": "approval_pending", "request_id": request_id}
        self._event(None, "request_denied", requester=requester, link=link, action=action, reason=reason)
        return {"accepted": False, "reason": reason, "request_id": None}

    def _review(self, request_id, key):
        record = self._requests[request_id]
        for i, stage in enumerate(self._routes[key], 1):
            yield self._env.timeout(stage["delay"])
            reviewer, decision = stage["reviewer"], stage["decision"]
            if decision == "escalate":
                self._event(request_id, "escalated", stage=i, reviewer=reviewer)
                continue
            outcome = None
            if decision == "approve":
                outcome = self._execute(reviewer, record["link"], record["action"])
                status = "approved" if outcome["accepted"] else "execution_denied"
            else:
                status = "rejected"
            record.update(status=status, resolved_at=self._env.now, reviewer=reviewer,
                          sourcing_sequence=outcome["sequence"] if outcome else None)
            self._pending.remove(key)
            self._event(request_id, status, stage=i, reviewer=reviewer,
                        reason=outcome["reason"] if outcome else "review_rejected",
                        sourcing_sequence=record["sourcing_sequence"])

    def available(self, actor):
        if self._env.now >= self._horizon:
            return []
        return [{"link": link, "action": action}
                for requester, link, action in sorted(self._routes)
                if requester == actor and (requester, link, action) not in self._pending]

    @property
    def audit(self):
        return deepcopy(self._audit)

    def snapshot(self):
        records = list(self._requests.values())
        resolved = [r["resolved_at"] - r["submitted_at"] for r in records
                    if r["resolved_at"] is not None]
        return deepcopy({
            "requests": records,
            "submitted": len(records),
            "request_denied": sum(r["event"] == "request_denied" for r in self._audit),
            "escalations": sum(r["event"] == "escalated" for r in self._audit),
            **{status: sum(r["status"] == status for r in records)
               for status in ("pending", "approved", "rejected", "execution_denied")},
            "mean_resolved_delay": sum(resolved) / len(resolved) if resolved else None,
        })
