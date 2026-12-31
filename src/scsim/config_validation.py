"""Shared validation helpers for versioned configuration schemas."""
import math


class ConfigError(ValueError):
    """Invalid or unsupported network definition."""


def fields(value, required, context, optional=()):
    if not isinstance(value, dict):
        raise ConfigError(f"{context}: expected mapping")
    missing = set(required) - value.keys()
    unknown = value.keys() - set(required) - set(optional)
    if missing or unknown:
        raise ConfigError(f"{context}: missing {sorted(missing)}, unknown {sorted(unknown)}")


def number(value, context, positive=False):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or value < 0 or (positive and value == 0)):
        raise ConfigError(f"{context}: invalid numeric value {value!r}")


def validate_seed(seed, context="simulation.seed"):
    if type(seed) is not int or seed < 0:
        raise ConfigError(f"{context}: expected nonnegative integer")
