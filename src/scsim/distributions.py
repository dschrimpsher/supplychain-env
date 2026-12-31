"""Positive scalar/distribution inputs and isolated, replayable RNG streams."""
import hashlib
import json
import math
import random

from scsim.config_validation import ConfigError, fields, number, validate_seed


PARAMETERS = {
    "constant": ("value",),
    "uniform": ("low", "high"),
    "discrete_uniform": ("low", "high"),
    "triangular": ("low", "mode", "high"),
    "exponential": ("mean",),
    "empirical": ("values",),
}


def validate_distribution(spec, context):
    """Accept a positive scalar or a strictly specified positive distribution."""
    if not isinstance(spec, dict):
        number(spec, context, True)
        return
    kind = spec.get("distribution")
    if not isinstance(kind, str) or kind not in PARAMETERS:
        raise ConfigError(f"{context}: unsupported distribution {kind!r}")
    fields(spec, ("distribution", *PARAMETERS[kind]), context)
    if kind == "empirical":
        values = spec["values"]
        if not isinstance(values, list) or not values:
            raise ConfigError(f"{context}.values: expected nonempty list")
        for value in values:
            number(value, f"{context}.values", True)
        return
    for key in PARAMETERS[kind]:
        number(spec[key], f"{context}.{key}", True)
    if kind in ("uniform", "discrete_uniform", "triangular"):
        if spec["low"] > spec["high"]:
            raise ConfigError(f"{context}: require low <= high")
    if kind == "triangular" and not spec["low"] <= spec["mode"] <= spec["high"]:
        raise ConfigError(f"{context}: require low <= mode <= high")
    if kind == "discrete_uniform" and any(type(spec[k]) is not int for k in ("low", "high")):
        raise ConfigError(f"{context}: discrete_uniform requires integer bounds")


def is_stochastic(spec):
    return isinstance(spec, dict) and spec["distribution"] != "constant"


def _child_seed(seed, key):
    # Stable across process launches and independent of input ordering. Do not
    # use Python's randomized hash() or a shared global RNG.
    material = json.dumps(["scsim-stream-v1", seed, *key], ensure_ascii=True)
    return int.from_bytes(hashlib.sha256(material.encode()).digest(), "big")


class SampleStream:
    def __init__(self, spec, seed, key):
        validate_distribution(spec, ".".join(key))
        validate_seed(seed)
        self.spec = spec
        self.key = tuple(key)
        self._rng = random.Random(_child_seed(seed, self.key))
        self._armed = False
        self._digest = hashlib.sha256()
        self.draw_count = 0

    def arm(self):
        """Called after backend construction, before advancing simulation time."""
        self._armed = True

    def _sample(self):
        spec, rng = self.spec, self._rng
        kind = spec["distribution"]
        if kind == "uniform":
            return rng.uniform(spec["low"], spec["high"])
        if kind == "discrete_uniform":
            return rng.randint(spec["low"], spec["high"])
        if kind == "triangular":
            return rng.triangular(spec["low"], spec["high"], spec["mode"])
        if kind == "exponential":
            # Avoid exactly zero (the native event loop requires progress).
            fraction = rng.random()
            while fraction == 0:
                fraction = rng.random()
            return -math.log1p(-fraction) * spec["mean"]
        if kind == "empirical":
            return rng.choice(spec["values"])
        return spec["value"]

    def __call__(self):
        if not self._armed:
            # Native constructors probe callbacks (sometimes twice). A preview
            # is not a simulated draw; restore RNG state after each probe.
            state = self._rng.getstate()
            try:
                value = self._sample()
            finally:
                self._rng.setstate(state)
        else:
            value = self._sample()
        number(value, ".".join(self.key), True)
        if self._armed:
            self.draw_count += 1
            self._digest.update((json.dumps(value, allow_nan=False) + "\n").encode())
        return value

    def statistics(self):
        return {"draw_count": self.draw_count, "sample_digest": self._digest.hexdigest()}

    def __repr__(self):
        return f"SampleStream({self.key!r}, draws={self.draw_count})"


class StreamRegistry:
    """Fresh per-build registry; each entity/parameter gets a private RNG."""
    def __init__(self, seed):
        if seed is not None:
            validate_seed(seed)
        self.seed = seed
        self.streams = {}

    def model(self, spec, *key):
        validate_distribution(spec, ".".join(key))
        if not is_stochastic(spec):
            value = spec["value"] if isinstance(spec, dict) else spec
            return lambda: value
        if self.seed is None:
            raise ConfigError("Stochastic inputs require simulation.seed in the network or scenario")
        stream = SampleStream(spec, self.seed, key)
        self.streams[key] = stream
        return stream

    def arm(self):
        for stream in self.streams.values():
            stream.arm()

    def statistics(self):
        result = {}
        for (kind, entity, field), stream in self.streams.items():
            result.setdefault(kind, {}).setdefault(entity, {})[field] = stream.statistics()
        return result

    def __repr__(self):
        return f"StreamRegistry(seed={self.seed!r}, streams={len(self.streams)})"
