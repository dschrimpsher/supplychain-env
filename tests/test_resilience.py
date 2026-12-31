"""Independent customer-service, exposure, recovery, and cost measurement."""
import csv
from copy import deepcopy
import json
from pathlib import Path

import pytest
import SupplyNetPy.Components as scm

from scsim.config_validation import ConfigError
from scsim.experiment_config import load_experiment, run_experiment, summarize_confirmation, write_results
from scsim.resilience import CustomerLedger, CustomerOrder, make_report, measurement_settings, service_report
from scsim.scenario_config import build_scenario, load_scenario, run_scenario

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def load(name="resilience_retail_outage"):
    return load_scenario(CONFIGS / "scenarios" / f"{name}.yaml")


def test_offered_demand_includes_rejected_customers_and_pairs():
    experiment = load_experiment(CONFIGS / "experiments/resilience_retail_paired.yaml")
    result = run_experiment(experiment)
    control, outage = result.runs
    assert control["demand_fingerprint"] == outage["demand_fingerprint"]
    assert control["customer_demand_units"] == outage["customer_demand_units"] == 200
    assert outage["native_customer_placed_units"] == 150
    assert outage["customer_rejected_disrupted_units"] == 50
    assert outage["customer_fulfilled_units"] == 150
    assert outage["customer_fill_rate_pct"] == 75
    assert result.pairs[0]["customer_fill_rate_pct"] == -25


def test_hand_calculated_recovery_and_transport():
    result = run_scenario(load())
    report = result["resilience"]
    metrics = report["metrics"]
    assert [r["on_time_fill_pct"] for r in report["bins"]] == [100, 0, 100, 100]
    assert metrics["resilience_min_bin_fill_pct"] == 0
    assert metrics["resilience_below_target_time"] == 5
    assert metrics["resilience_deficit_pp_time"] == 475
    assert metrics["resilience_outage_time"] == metrics["resilience_target_outage_time"] == 5
    assert metrics["resilience_recovery_time"] == 10
    assert metrics["resilience_recovery_onset_time"] == 0
    assert metrics["resilience_recovery_followup_time"] == 10
    assert report["recovery_status"] == "confirmed"
    assert metrics["resilience_transport_order_cost"] == result["transportation_cost"] == 20
    assert metrics["resilience_transport_cost_per_fulfilled_unit"] == pytest.approx(20 / 150)
    assert sum(r["transport_order_cost"] for r in report["bins"]) == 20
    assert metrics["resilience_transport_post_outage_cost"] == sum(
        r["transport_order_cost"] for r in report["bins"] if r["start"] >= 10)


def test_no_outage_is_not_zero_recovery():
    r = run_scenario(load("resilience_retail_control"))["resilience"]
    assert r["recovery_status"] == "no_outage"
    assert r["metrics"]["resilience_recovery_time"] is None
    assert r["metrics"]["resilience_recovery_confirmed"] is None
    assert r["metrics"]["resilience_outage_time"] == 0


def test_right_censored_recovery():
    case = load()
    case.definition["disruptions"][0].update(start=10, duration=5)
    r = run_scenario(case)["resilience"]
    assert r["recovery_status"] == "not_confirmed_by_horizon"
    assert r["metrics"]["resilience_recovery_time"] is None
    assert r["metrics"]["resilience_recovery_confirmed"] == 0
    assert r["metrics"]["resilience_recovery_followup_time"] == 5


def test_delivery_cohort_and_censoring_with_native_delay():
    case = load("resilience_retail_control")
    network = build_scenario(case)
    # The YAML network uses zero customer lead time; exercise the native
    # delayed-delivery hook without introducing another configuration feature.
    network["demands"]["D1"].lead_time = lambda: 2
    scm.simulate_sc_net(network, sim_time=20, logging=False)
    one_day = make_report(network, 20, {"service_deadline": 1})
    assert one_day["metrics"]["customer_demand_units"] == 200
    assert one_day["metrics"]["customer_fulfilled_units"] == 180
    assert one_day["metrics"]["resilience_matured_demand_units"] == 190
    assert one_day["metrics"]["resilience_on_time_fill_pct"] == 0
    two_days = make_report(network, 20, {"service_deadline": 2})
    assert two_days["metrics"]["resilience_matured_demand_units"] == 180
    assert two_days["metrics"]["resilience_on_time_fill_pct"] == 100
    assert two_days["bins"][-1]["fully_observable"] is False


def test_empty_bins_break_recovery_and_overlap_exposure():
    ledger = CustomerLedger({"demands": {}, "links": {}})
    ledger.orders["D"] = {
        "1": CustomerOrder(1, 10, deliveries=[(1, 10)]),
        "2": CustomerOrder(11, 10, deliveries=[(11, 10)]),
        "3": CustomerOrder(21, 10, deliveries=[(21, 10)]),
    }
    realized = {"windows": [
        {"target_type": "node", "target": "A", "start": 2, "duration": 5},
        {"target_type": "link", "target": "L", "start": 4, "duration": 4},
    ]}
    r = service_report(ledger, 25, realized)
    assert r["metrics"]["resilience_outage_time"] == 6
    assert r["metrics"]["resilience_target_outage_time"] == 9
    assert r["metrics"]["resilience_observed_time"] == 15
    assert r["bins"][3]["on_time_fill_pct"] is None
    assert r["recovery_status"] == "not_confirmed_by_horizon"


def test_empty_measurement_is_undefined_not_perfect():
    ledger = CustomerLedger({"demands": {}, "links": {}})
    r = service_report(ledger, 10, {"windows": []})
    assert r["metrics"]["customer_fill_rate_pct"] is None
    assert r["metrics"]["resilience_below_target_time"] is None
    assert r["metrics"]["resilience_deficit_pp_time"] is None
    assert r["metrics"]["resilience_observed_time"] == 0


def test_partial_delivery_attributed_to_origin_and_deadline():
    ledger = CustomerLedger({"demands": {}, "links": {}})
    ledger.orders["D"] = {"1": CustomerOrder(4, 10, deliveries=[(5, 4), (8, 6)])}
    report = service_report(ledger, 10, {"windows": []}, {"service_deadline": 2})
    first, second = report["bins"]
    assert first["delivered_by_horizon_units"] == 10
    assert first["on_time_units"] == 4
    assert first["on_time_fill_pct"] == 40
    assert second["offered_units"] == 0 and second["on_time_fill_pct"] is None


@pytest.mark.parametrize("settings", [
    {"bin_width": 0}, {"bin_width": 0.000001}, {"target_fill_pct": 101},
    {"service_deadline": -1}, {"recovery_bins": True}, {"recovery_bins": 0},
    {"unknown": 2},
])
def test_invalid_measurement(settings):
    with pytest.raises(ConfigError):
        measurement_settings(settings, 20)


def test_monitor_replay_and_checkpoint_independence():
    case = load()
    original = deepcopy(case)
    first = run_scenario(case)
    assert case == original
    case.definition["checkpoints"] = {"early": 3, "during": 7, "late": 17}
    second = run_scenario(case)
    assert first["resilience"] == second["resilience"]
    assert first["fulfillment_received_by_customers"] == second["fulfillment_received_by_customers"]


def test_resilience_exports(tmp_path):
    result = run_experiment(load_experiment(CONFIGS / "experiments/resilience_retail_paired.yaml"))
    directory = write_results(result, tmp_path / "out")
    reports = [json.loads(line) for line in (directory / "resilience.jsonl").read_text().splitlines()]
    assert reports == result.resilience_reports
    with (directory / "resilience_bins.csv").open(newline="") as stream:
        bins = list(csv.DictReader(stream))
    assert len(bins) == 8
    assert bins[5]["on_time_fill_pct"] == "0.0"
    manifest = json.loads((directory / "manifest.json").read_text())
    assert manifest["resilience"] == result.resilience_reports[0]["settings"]
    assert result.pairs[0]["resilience_recovery_time"] is None


def test_confirmation_proportion_uses_bounded_wilson_interval():
    row = summarize_confirmation([1, 1] + [0] * 28)
    assert row["mean"] == pytest.approx(2 / 30)
    assert row["ci95_low"] == pytest.approx(0.018477, abs=1e-5)
    assert row["ci95_high"] == pytest.approx(0.213235, abs=1e-5)
    assert row["critical_df"] is None
    assert summarize_confirmation([1])["ci95_low"] is None
