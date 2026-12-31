"""Exogenous recurrent outage models; realize schedules before simulation starts."""
from collections import defaultdict
from copy import deepcopy
import math

from scsim.config_validation import ConfigError, fields
from scsim.distributions import StreamRegistry, validate_distribution

MAX_EVENTS_PER_MODEL = 100_000


def validate_models(models, targets, facilities):
    if not isinstance(models, list):
        raise ConfigError("disruption_models: expected list")
    ids = set()
    for model in models:
        fields(model, ("id", "targets", "uptime", "duration"), "disruption_model")
        key = model["id"]
        if not isinstance(key, str) or not key.strip() or key in ids:
            raise ConfigError("disruption_model.id: expected unique nonempty string")
        ids.add(key)
        if not isinstance(model["targets"], list) or not model["targets"]:
            raise ConfigError("disruption_model.targets: expected nonempty list")
        expanded = set()
        for target in model["targets"]:
            fields(target, ("target_type", "target"), "disruption_model.target")
            kind, name = target["target_type"], target["target"]
            if not isinstance(kind, str) or kind not in targets:
                raise ConfigError("disruption_model.target_type: expected node or link or facility")
            if not isinstance(name, str) or name not in targets[kind]:
                raise ConfigError(f"disruption_model: unknown {kind} target {name!r}")
            members = {("node", m) for m in facilities[name]} if kind == "facility" else {(kind, name)}
            if expanded & members:
                raise ConfigError("disruption_model: duplicate expanded target")
            expanded.update(members)
        for field in ("uptime", "duration"):
            validate_distribution(model[field], f"disruption_model.{key}.{field}")


def realize(models, explicit, facilities, horizon, seed):
    """Return generated episodes and a canonical union of native target windows.

    Each model alternates an up interval and a down interval, beginning up at
    time zero. Group targets share an episode. Different models run independently
    even if their targets overlap. All draws occur before native construction.
    """
    if not models:
        windows = []
        for event in explicit:
            kind, name = event["target_type"], event["target"]
            members = [("node", m) for m in facilities[name]] if kind == "facility" else [(kind, name)]
            for target_type, target in members:
                windows.append({**event, "target_type": target_type, "target": target})
        return {"episodes": [], "windows": sorted(windows, key=lambda e: (
            e["target_type"], e["target"], e["start"])), "random_streams": {}}
    registry = StreamRegistry(seed)
    callables = [
        (model, registry.model(model["uptime"], "disruption", model["id"], "uptime"),
         registry.model(model["duration"], "disruption", model["id"], "duration"))
        for model in sorted(models, key=lambda m: m["id"])
    ]
    registry.arm()
    episodes = []
    expanded = defaultdict(list)

    def add(target, start, end):
        kind, name = target["target_type"], target["target"]
        members = [("node", m) for m in facilities[name]] if kind == "facility" else [(kind, name)]
        for member in members:
            expanded[member].append((start, end))

    for event in explicit:
        add(event, event["start"], event["start"] + event["duration"])
    for model, uptime, duration in callables:
        end = 0
        count = 0
        while end < horizon:
            start = end + uptime()
            if start >= horizon:
                break
            if start <= end:
                raise ConfigError(f"disruption_model {model['id']}: uptime does not advance clock")
            count += 1
            if count > MAX_EVENTS_PER_MODEL:
                raise ConfigError(f"disruption_model {model['id']}: exceeds {MAX_EVENTS_PER_MODEL} episodes")
            sampled_duration = duration()
            end = min(horizon, start + sampled_duration)
            if end <= start:
                raise ConfigError(f"disruption_model {model['id']}: duration does not advance clock")
            episode = {"model_id": model["id"], "start": start, "end": end,
                       "sampled_duration": sampled_duration,
                       "targets": deepcopy(model["targets"])}
            episodes.append(episode)
            for target in model["targets"]:
                add(target, start, end)
    windows = []
    for (kind, name), intervals in sorted(expanded.items()):
        merged = []
        for start, end in sorted(intervals):
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(end, merged[-1][1])
            else:
                merged.append([start, end])
        for start, end in merged:
            length = end - start
            # Avoid a rounded reconstruction exceeding the horizon.
            if start + length > end:
                length = math.nextafter(length, 0)
            windows.append({"target_type": kind, "target": name, "start": start, "duration": length})
    return {"episodes": sorted(episodes, key=lambda e: (e["start"], e["model_id"])),
            "windows": windows, "random_streams": registry.statistics()}


def schedule_map(windows):
    schedules = defaultdict(list)
    for event in windows:
        schedules[event["target_type"], event["target"]].append((event["start"], event["duration"]))
    return schedules
