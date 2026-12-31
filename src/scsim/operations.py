"""Explicit external replenishment authority for manually controlled sites."""
from scsim.config_validation import ConfigError, fields, number


def validate_operations(config, network):
    fields(config, ("manual_nodes", "authorities"), "operations")
    eligible = {node["id"] for node in network["nodes"] if "replenishment" in node}
    manual = config["manual_nodes"]
    if not isinstance(manual, list) or any(not isinstance(n, str) or n not in eligible for n in manual):
        raise ConfigError("operations.manual_nodes: expected list of replenishing site IDs")
    if len(set(manual)) != len(manual):
        raise ConfigError("operations.manual_nodes: duplicate site")
    authorities = config["authorities"]
    if not isinstance(authorities, dict):
        raise ConfigError("operations.authorities: expected mapping")
    for actor, scope in authorities.items():
        if not isinstance(actor, str) or not actor.strip() or not isinstance(scope, dict):
            raise ConfigError("operations.authorities: expected actor to site mapping")
        for node, limit in scope.items():
            if node not in manual:
                raise ConfigError(f"operations.authorities: site {node!r} is not manually controlled")
            fields(limit, ("max_quantity",), "operations.authority")
            number(limit["max_quantity"], "operations.authority.max_quantity", True)
