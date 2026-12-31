"""Customer-service measurement independent of native aggregate accounting."""
from bisect import bisect_right
from dataclasses import dataclass, field
import hashlib
import json
import math

from scsim.config_validation import ConfigError, fields, number


DEFAULTS = {"bin_width": 5, "target_fill_pct": 95, "recovery_bins": 2, "service_deadline": 0}
MAX_BINS = 100_000


def measurement_settings(settings, horizon):
    if settings is None:
        settings = {}
    fields(settings, (), "resilience", tuple(DEFAULTS))
    result = {**DEFAULTS, **settings}
    number(result["bin_width"], "resilience.bin_width", True)
    number(result["target_fill_pct"], "resilience.target_fill_pct", True)
    if result["target_fill_pct"] > 100:
        raise ConfigError("resilience.target_fill_pct: must not exceed 100")
    number(result["service_deadline"], "resilience.service_deadline")
    if type(result["recovery_bins"]) is not int or result["recovery_bins"] <= 0:
        raise ConfigError("resilience.recovery_bins: expected positive integer")
    if horizon / result["bin_width"] > MAX_BINS:
        raise ConfigError(f"resilience: at most {MAX_BINS} observation bins")
    return result


@dataclass
class CustomerOrder:
    at: float
    quantity: float
    rejected_at_disrupted_site: bool = False
    deliveries: list = field(default_factory=list)


class CustomerLedger:
    """Observe native customer arrival and completed delivery callbacks.

    Install on fresh demands before advancing SimPy. No new events, policy
    choices or random draws are introduced. Native 0.5.1 delivery callbacks are
    version-specific; independently reconcile observed counts at the horizon.
    """

    def __init__(self, network):
        self.orders = {key: {} for key in network["demands"]}
        self.transport_events = []
        self._live = {key: {"offered_units": 0, "delivered_units": 0, "rejected_units": 0}
                      for key in network["demands"]}
        self._live_transport_cost = 0
        self.link_orders = {key: 0 for key in network["links"]}
        for key, demand in network["demands"].items():
            demand.customer = self._arrival(key, demand, demand.customer)
            demand._process_delivery = self._delivery(key, demand, demand._process_delivery)
            demand.delivery_cost = self._delivery_cost(key, demand, demand.delivery_cost)
        for key, link in network["links"].items():
            link.stats.record_order = self._link_order(key, link, link.stats.record_order)

    def _arrival(self, key, demand, native):
        def customer(customer_id, order_quantity):
            if customer_id in self.orders[key]:
                raise RuntimeError(f"Duplicate customer order {key}/{customer_id}")
            self.orders[key][customer_id] = CustomerOrder(
                demand.env.now, order_quantity, demand.demand_node.node_status != "active")
            self._live[key]["offered_units"] += order_quantity
            if self.orders[key][customer_id].rejected_at_disrupted_site:
                self._live[key]["rejected_units"] += order_quantity
            yield from native(customer_id, order_quantity)
        return customer

    def _delivery(self, key, demand, native):
        def delivery(order_quantity, customer_id, get_event=None):
            yield from native(order_quantity, customer_id, get_event)
            self.orders[key][customer_id].deliveries.append((demand.env.now, order_quantity))
            self._live[key]["delivered_units"] += order_quantity
        return delivery

    def _delivery_cost(self, key, demand, native):
        def cost():
            amount = native()
            self.transport_events.append((demand.env.now, amount))
            self._live_transport_cost += amount
            return amount
        return cost

    def _link_order(self, key, link, native):
        def record(quantity):
            native(quantity)
            self.link_orders[key] += 1
            self.transport_events.append((link.env.now, link.cost))
            self._live_transport_cost += link.cost
        return record

    def live_metrics(self):
        """As-of-now service counters, without exposing future realized outages."""
        by_demand = {key: dict(row) for key, row in self._live.items()}
        offered = sum(row["offered_units"] for row in by_demand.values())
        delivered = sum(row["delivered_units"] for row in by_demand.values())
        return {"customer_demand_units": offered, "customer_fulfilled_units": delivered,
                "customer_unfulfilled_units": offered - delivered,
                "customer_fill_rate_pct": 100 * delivered / offered if offered else None,
                "customer_rejected_disrupted_units": sum(row["rejected_units"] for row in by_demand.values()),
                "resilience_transport_order_cost": self._live_transport_cost,
                "by_demand": by_demand}

    def fingerprints(self):
        result = {}
        for key, orders in sorted(self.orders.items()):
            digest = hashlib.sha256()
            for ident, order in orders.items():
                digest.update((json.dumps([ident, order.at, order.quantity], allow_nan=False) + "\n").encode())
            result[key] = {"orders": len(orders), "units": sum(o.quantity for o in orders.values()),
                           "digest": digest.hexdigest()}
        return result

    def reconcile(self, network):
        for key, count in self.link_orders.items():
            if count != network["links"][key].stats.demand_placed[0]:
                raise RuntimeError(f"Transport order reconciliation failed for {key}")
        for key, orders in self.orders.items():
            stats = network["demands"][key].stats
            accepted = [o for o in orders.values() if not o.rejected_at_disrupted_site]
            delivered = sum(q for o in orders.values() for _, q in o.deliveries)
            if len(accepted) != stats.demand_placed[0] or not math.isclose(
                    sum(o.quantity for o in accepted), stats.demand_placed[1], abs_tol=1e-8):
                raise RuntimeError(f"Customer arrival reconciliation failed for {key}")
            if not math.isclose(delivered, stats.fulfillment_received[1], abs_tol=1e-8):
                raise RuntimeError(f"Customer delivery reconciliation failed for {key}")
            for order in orders.values():
                total = sum(q for _, q in order.deliveries)
                if total > order.quantity and not math.isclose(total, order.quantity, abs_tol=1e-8):
                    raise RuntimeError(f"Excess delivery for customer stream {key}")


def _union(windows):
    merged = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end])
    return merged


def service_report(ledger, horizon, realized, settings=None):
    """Arrival-cohort service, with SLA-maturity and explicit censoring rules."""
    config = measurement_settings(settings, horizon)
    width, deadline = config["bin_width"], config["service_deadline"]
    target, required = config["target_fill_pct"], config["recovery_bins"]
    starts = [i * width for i in range(max(1, math.ceil(horizon / width))) if i * width < horizon]
    bins = [{"start": start, "end": min(horizon, (i + 1) * width),
             "offered_units": 0, "delivered_by_horizon_units": 0,
             "matured_offered_units": 0, "on_time_units": 0,
             "rejected_at_disrupted_site_units": 0, "transport_order_cost": 0}
            for i, start in enumerate(starts)]
    by_demand = {}
    for key, orders in sorted(ledger.orders.items()):
        totals = {k: 0 for k in ("offered_units", "delivered_by_horizon_units",
                                  "matured_offered_units", "on_time_units",
                                  "rejected_at_disrupted_site_units")}
        for order in orders.values():
            row = bins[bisect_right(starts, order.at) - 1]
            due = order.at + deadline
            matured = due < horizon  # exclusive simulation horizon
            values = {
                "offered_units": order.quantity,
                "delivered_by_horizon_units": sum(q for at, q in order.deliveries if at < horizon),
                "matured_offered_units": order.quantity if matured else 0,
                "on_time_units": sum(q for at, q in order.deliveries if at <= due) if matured else 0,
                "rejected_at_disrupted_site_units": order.quantity if order.rejected_at_disrupted_site else 0,
            }
            for metric, value in values.items():
                row[metric] += value
                totals[metric] += value
        by_demand[key] = totals
    observed = []
    for row in bins:
        count = row["matured_offered_units"]
        row["on_time_fill_pct"] = 100 * row["on_time_units"] / count if count else None
        row["fully_observable"] = row["end"] + deadline <= horizon
        row["full_width"] = math.isclose(row["end"] - row["start"], width, rel_tol=1e-9, abs_tol=0)
        if row["fully_observable"] and count:
            observed.append(row)

    total = {k: sum(item[k] for item in by_demand.values()) for k in (
        "offered_units", "delivered_by_horizon_units", "matured_offered_units",
        "on_time_units", "rejected_at_disrupted_site_units")}
    intervals = [(w["start"], w["start"] + w["duration"]) for w in realized["windows"]]
    union = _union(intervals)
    outage_starts = [start for start, _ in union]
    last_end = union[-1][1] if union else None
    transport_total = 0
    during_cost, post_cost = 0, 0
    for at, amount in ledger.transport_events:
        if at >= horizon:
            continue
        transport_total += amount
        bins[bisect_right(starts, at) - 1]["transport_order_cost"] += amount
        index = bisect_right(outage_starts, at) - 1
        if index >= 0 and at < union[index][1]:
            during_cost += amount
        if last_end is not None and at >= last_end:
            post_cost += amount
    recovery = None
    recovery_onset = None
    streak_start = None
    status = "no_outage" if last_end is None else "not_confirmed_by_horizon"
    streak = 0
    if last_end is not None:
        for row in bins:
            if row["start"] < last_end:
                continue
            if (row["full_width"] and row["fully_observable"] and
                    row["on_time_fill_pct"] is not None and row["on_time_fill_pct"] >= target):
                if streak == 0:
                    streak_start = row["start"]
                streak += 1
                if streak == required:
                    # Confirm only after the final cohort's deadline has passed.
                    recovery = row["end"] + deadline - last_end
                    recovery_onset = streak_start - last_end
                    status = "confirmed"
                    break
            else:
                streak = 0

    metrics = {
        "customer_demand_units": total["offered_units"],
        "customer_fulfilled_units": total["delivered_by_horizon_units"],
        "customer_fill_rate_pct": 100 * total["delivered_by_horizon_units"] / total["offered_units"]
        if total["offered_units"] else None,
        "customer_unfulfilled_units": total["offered_units"] - total["delivered_by_horizon_units"],
        "customer_rejected_disrupted_units": total["rejected_at_disrupted_site_units"],
        "resilience_on_time_fill_pct": 100 * total["on_time_units"] / total["matured_offered_units"]
        if total["matured_offered_units"] else None,
        "resilience_matured_demand_units": total["matured_offered_units"],
        "resilience_min_bin_fill_pct": min((r["on_time_fill_pct"] for r in observed), default=None),
        "resilience_observed_time": sum(r["end"] - r["start"] for r in observed),
        "resilience_below_target_time": sum(r["end"] - r["start"] for r in observed
                                            if r["on_time_fill_pct"] < target) if observed else None,
        "resilience_deficit_pp_time": sum((r["end"] - r["start"]) * max(0, target - r["on_time_fill_pct"])
                                           for r in observed) if observed else None,
        "resilience_outage_time": sum(end - start for start, end in union),
        "resilience_target_outage_time": sum(end - start for start, end in intervals),
        "resilience_recovery_time": recovery,
        "resilience_recovery_onset_time": recovery_onset,
        "resilience_recovery_confirmed": None if last_end is None else int(status == "confirmed"),
        "resilience_recovery_followup_time": horizon - last_end if last_end is not None else None,
        "resilience_transport_order_cost": transport_total,
        "resilience_transport_during_outage_cost": during_cost,
        "resilience_transport_post_outage_cost": post_cost if last_end is not None else None,
        "resilience_transport_cost_per_fulfilled_unit": (
            transport_total / total["delivered_by_horizon_units"] if total["delivered_by_horizon_units"] else None),
    }
    return {"settings": config, "metrics": metrics, "recovery_status": status,
            "last_outage_end": last_end, "by_demand": by_demand, "bins": bins,
            "demand_fingerprints": ledger.fingerprints()}


def make_report(network, horizon, settings=None):
    ledger = network["customer_ledger"]
    ledger.reconcile(network)
    report = service_report(ledger, horizon, network["scenario_disruptions"], settings)
    # Reconcile event-based transport charges to native aggregate; no internal
    # procurement transfer prices or inventory valuation in this measure.
    transport = report["metrics"]["resilience_transport_order_cost"]
    native = network["transportation_cost"]
    if not math.isclose(transport, native, abs_tol=1e-8):
        raise RuntimeError("Transport cost reconciliation failed")
    return report
