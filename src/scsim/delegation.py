"""Bounded, temporary sourcing authority; no transitive delegation."""
from copy import deepcopy
import math

from scsim.config_validation import ConfigError, fields, number


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{label}: expected nonempty string")


def validate_delegation(config, authorities, relationships, transitions, horizon):
    fields(config, ("grants",), "delegation", ("events",))
    grants = config["grants"]
    if not isinstance(grants, list):
        raise ConfigError("delegation.grants: expected list")
    identifiers = set()
    for grant in grants:
        fields(grant, ("id", "grantor", "grantee", "link", "actions", "max_duration"), "delegation.grant")
        for key in ("id", "grantor", "grantee", "link"):
            _text(grant[key], f"delegation.grant.{key}")
        key, grantor, grantee, link = (grant[k] for k in ("id", "grantor", "grantee", "link"))
        if key in identifiers:
            raise ConfigError("delegation.grant: duplicate id")
        identifiers.add(key)
        if grantor == grantee or grantor not in authorities or grantee not in authorities or link not in relationships:
            raise ConfigError("delegation.grant: invalid grantor, grantee or link")
        actions = grant["actions"]
        if not isinstance(actions, list) or not actions or any(
                not isinstance(a, str) or a not in transitions for a in actions):
            raise ConfigError("delegation.grant: expected nonempty action list")
        if len(set(actions)) != len(actions):
            raise ConfigError("delegation.grant: duplicate action")
        if not set(actions) <= set(authorities[grantor].get(link, [])):
            raise ConfigError("delegation.grant: grantor lacks base authority")
        number(grant["max_duration"], "delegation.grant.max_duration", True)
    events = config.get("events", [])
    if not isinstance(events, list):
        raise ConfigError("delegation.events: expected list")
    for event in events:
        fields(event, ("at", "actor", "grant", "operation"), "delegation.event", ("duration",))
        number(event["at"], "delegation.event.at")
        if event["at"] >= horizon:
            raise ConfigError("delegation.event.at: must precede horizon")
        validate_request({k: v for k, v in event.items() if k not in ("at", "actor")})
        _text(event["actor"], "delegation.event.actor")


def validate_request(request):
    """Validate shape only; scope and duration limits are runtime decisions."""
    fields(request, ("grant", "operation"), "delegation.request", ("duration",))
    _text(request["grant"], "delegation.request.grant")
    if request["operation"] == "grant":
        if "duration" not in request:
            raise ConfigError("delegation.request: grant requires duration")
        number(request["duration"], "delegation.request.duration", True)
    elif request["operation"] == "revoke":
        if "duration" in request:
            raise ConfigError("delegation.request: revoke cannot have duration")
    else:
        raise ConfigError("delegation.request.operation: expected grant or revoke")


class DelegationController:
    """Explicit managers grant/revoke named scopes for a bounded interval.

    Authority is effective on [granted_at, expires_at), even at a pre-event
    decision boundary. An expiry event records completion without undoing
    sourcing transitions, committed shipments, or other overlapping grants.
    """

    def __init__(self, env, horizon, config):
        self._env, self._horizon = env, horizon
        self._templates = {g["id"]: deepcopy(g) for g in config["grants"]}
        self._records = []
        self._audit = []

    def _active(self, record):
        return record["revoked_at"] is None and self._env.now < record["expires_at"]

    def _current(self, grant):
        return next((r for r in reversed(self._records) if r["grant"] == grant and self._active(r)), None)

    def _event(self, actor, grant, operation, accepted, reason, record=None, duration=None):
        row = {"sequence": len(self._audit) + 1, "time": self._env.now,
               "actor": actor, "grant": grant, "operation": operation,
               "accepted": accepted, "reason": reason,
               "instance": record["instance"] if record else None,
               "requested_duration": duration}
        self._audit.append(row)
        return deepcopy(row)

    def apply(self, actor, grant, operation, duration=None):
        request = {"grant": grant, "operation": operation}
        if duration is not None:
            request["duration"] = duration
        validate_request(request)
        _text(actor, "delegation.request.actor")
        template = self._templates.get(grant)
        current = self._current(grant)
        record = None
        if self._env.now >= self._horizon:
            reason = "outside_horizon"
        elif template is None:
            reason = "unknown_grant"
        elif actor != template["grantor"]:
            reason = "not_authorized"
        elif operation == "grant":
            if current is not None:
                reason = "already_active"
            elif duration > template["max_duration"]:
                reason = "duration_limit"
            elif not math.isfinite(self._env.now + duration) or self._env.now + duration <= self._env.now:
                reason = "duration_not_advancing"
            else:
                record = {"instance": len(self._records) + 1, "grant": grant,
                          "grantor": actor, "grantee": template["grantee"],
                          "link": template["link"], "actions": deepcopy(template["actions"]),
                          "granted_at": self._env.now, "expires_at": self._env.now + duration,
                          "revoked_at": None}
                self._records.append(record)
                self._env.process(self._expiry(record))
                reason = "granted"
        elif current is None:
            reason = "not_active"
        else:
            record = current
            record["revoked_at"] = self._env.now
            reason = "revoked"
        return self._event(actor, grant, operation, reason in ("granted", "revoked"), reason, record, duration)

    def _expiry(self, record):
        yield self._env.timeout(record["expires_at"] - self._env.now)
        if record["revoked_at"] is None and self._env.now < self._horizon:
            self._event(None, record["grant"], "expire", True, "expired", record)

    def actions(self, actor, link):
        return {action for r in self._records
                if r["grantee"] == actor and r["link"] == link and self._active(r)
                for action in r["actions"]}

    def active_instances(self, actor, link, action):
        return [r["instance"] for r in self._records if self._active(r) and
                r["grantee"] == actor and r["link"] == link and action in r["actions"]]

    def available(self, actor):
        if self._env.now >= self._horizon:
            return []
        return [{"grant": g["id"], "operation": "revoke"} if self._current(g["id"])
                else {"grant": g["id"], "operation": "grant", "max_duration": g["max_duration"]}
                for g in self._templates.values() if g["grantor"] == actor]

    @property
    def audit(self):
        return deepcopy(self._audit)

    def snapshot(self):
        records = [dict(r, status="revoked" if r["revoked_at"] is not None else
                        "active" if self._active(r) else "expired") for r in self._records]
        return deepcopy({
            "instances": records,
            "active": sum(r["status"] == "active" for r in records),
            "granted": len(records),
            "revoked": sum(r["status"] == "revoked" for r in records),
            "expired": sum(r["status"] == "expired" for r in records),
            "denied": sum(not row["accepted"] for row in self._audit),
        })
