"""Characterization tests for scheduled non-destructive disruptions."""
import pytest

from scsim.experiments.disruptions import (
    HORIZON, OUTAGE_DURATION, SCENARIOS, run_sim,
)


def order_delta(phases, site, start, end):
    return (
        phases[end]["supplier_orders"][site][1]
        - phases[start]["supplier_orders"][site][1]
    )


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_schedule_and_recovery(scenario):
    network = run_sim(scenario)
    phases = network["phase_snapshots"]
    failed_nodes, failed_links = SCENARIOS[scenario]
    assert network["demand_by_customers"] == [HORIZON, HORIZON * 5]
    # Freeze the verified scenario-level outcomes for the pinned backend.
    expected = {
        "control": (220, 0, 200),
        "supplier_failure": (220, 0, 200),
        "link_failure": (220, 0, 200),
        "both_suppliers": (180, 40, 150),
    }[scenario]
    fulfilled, lost, manufactured = expected
    assert network["fulfillment_received_by_customers"][1] == fulfilled
    assert network["lost_sales"][1] == lost
    assert phases["after"]["production"] == manufactured
    for site in ("A1", "A2"):
        stats = network["nodes"][site].stats
        affected = site in failed_nodes
        assert stats.disruptions == int(affected)
        assert stats.disrupted_time == (OUTAGE_DURATION if affected else 0)
        assert phases["before"]["node_status"][site] == "active"
        assert phases["during"]["node_status"][site] == (
            "inactive" if affected else "active"
        )
        assert phases["after"]["node_status"][site] == "active"
    link = network["links"]["LA1"].stats
    affected = "LA1" in failed_links
    assert link.disruptions == int(affected)
    assert link.disrupted_time == (OUTAGE_DURATION if affected else 0)
    assert phases["during"]["link_status"] == ("inactive" if affected else "active")
    assert phases["after"]["link_status"] == "active"


def test_control():
    phases = run_sim("control")["phase_snapshots"]
    assert order_delta(phases, "A1", "before", "during") > 0
    assert phases["after"]["supplier_orders"]["A2"] == [0, 0]


@pytest.mark.parametrize("scenario", ["supplier_failure", "link_failure"])
def test_failover_and_return(scenario):
    phases = run_sim(scenario)["phase_snapshots"]
    assert phases["before"]["supplier_orders"]["A1"][1] > 0
    assert phases["before"]["supplier_orders"]["A2"] == [0, 0]
    assert order_delta(phases, "A1", "before", "during") == 0
    assert order_delta(phases, "A2", "before", "during") > 0
    assert order_delta(phases, "A1", "during", "after") > 0
    assert order_delta(phases, "A2", "during", "after") == 0


def test_both_suppliers_block_production_planning():
    phases = run_sim("both_suppliers")["phase_snapshots"]
    for site in ("A1", "A2", "B1"):
        assert order_delta(phases, site, "before", "during") == 0
    # Previously planned production can continue even without new raw orders.
    assert phases["during"]["production"] > phases["before"]["production"]
    assert phases["during"]["factory_blocked"][0] > phases["before"]["factory_blocked"][0]
    assert order_delta(phases, "A1", "during", "after") > 0
    assert phases["after"]["production"] > phases["during"]["production"]
    assert phases["after"]["customer_fulfillment"][1] > phases["during"]["customer_fulfillment"][1]


def test_repeatability():
    assert (
        run_sim("both_suppliers")["phase_snapshots"]
        == run_sim("both_suppliers")["phase_snapshots"]
    )
