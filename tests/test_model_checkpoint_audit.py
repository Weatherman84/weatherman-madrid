from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path

import pandas as pd
import pytest

from weatherman.analytics import score_frame
from weatherman.model_checkpoint_audit import build_model_checkpoint_audit, capture_calibration_rows
from weatherman.nowcast import build_live_nowcast, fixed_d1_training_sample, station_calibration_sample


def payload():
    row = {"target_date": "2026-12-06", "model": "gfs_global", "source": "open-meteo",
           "model_run_at": "2026-12-06T00:00:00Z", "available_at": "2026-12-06T05:00:00Z",
           "fetched_at": "2026-12-06T10:57:00Z", "max_temp_c": 12.0}
    return {"airport": "LEMD", "research_only": True, "contains_credentials": False,
            "writes_production_database": False, "classification": "READ-ONLY DAILY ANALYSIS EXPORT",
            "generated_at": "2026-12-07T01:00:00Z", "actuals": [],
            "model_forecasts": [row], "checkpoints": [{
                "target_date": "2026-12-06", "checkpoint": "First Live @12:00",
                "checkpoint_at": "2026-12-06T11:00:00Z", "recorded_at": "2026-12-06T11:07:00Z",
                "checkpoint_status": "scheduled-causal", "checkpoint_reconstructed": False,
                "used_models": ["gfs_global"], "expected_models": ["gfs_global", "icon_eu"],
                "source_provenance": [{**row, "used_by_champion": True}],
            }]}


def test_stored_raw_is_joined_by_receipt_and_missing_parameters_stay_null():
    result = build_model_checkpoint_audit(payload())
    gfs, icon = result["rows"]
    assert gfs["raw_forecast_c"] == 12
    assert gfs["applied_bias_c"] is None and gfs["weight"] is None
    assert gfs["corrected_forecast_c"] is None and gfs["training_n"] is None
    assert gfs["training_start"] is None and gfs["training_policy_start"] == "2026-09-07"
    assert gfs["provider_available_by_checkpoint"] is True
    assert icon["raw_forecast_c"] is None and icon["used_by_champion"] is None
    assert not gfs["full_champion_replay_ready"]


def test_later_refetch_of_same_model_run_is_not_substituted():
    data = payload()
    data["model_forecasts"][0]["fetched_at"] = "2026-12-06T13:00:00Z"
    assert build_model_checkpoint_audit(data)["rows"][0]["raw_forecast_c"] is None


def test_conflicting_raw_values_fail_closed_but_identical_duplicates_are_ok():
    data = payload()
    data["model_forecasts"] *= 2
    assert build_model_checkpoint_audit(data)["rows"][0]["raw_forecast_c"] == 12
    data["model_forecasts"][1] = {**data["model_forecasts"][1], "max_temp_c": 13}
    row = build_model_checkpoint_audit(data)["rows"][0]
    assert row["raw_forecast_c"] is None and row["raw_status"] == "ambiguous_or_invalid_raw_values"


def test_duplicate_provenance_and_missing_receipts_are_explicit():
    data = payload()
    data["checkpoints"][0]["source_provenance"] *= 2
    assert build_model_checkpoint_audit(data)["rows"][0]["raw_status"] == "ambiguous_source_provenance"
    data = payload()
    data["checkpoints"][0]["source_provenance"][0]["fetched_at"] = None
    assert build_model_checkpoint_audit(data)["rows"][0]["raw_status"] == "missing_fetch_receipt"


def test_late_fetch_is_exported_as_receipt_evidence_without_certifying_causality():
    data = payload()
    for row in [data["model_forecasts"][0], data["checkpoints"][0]["source_provenance"][0]]:
        row["fetched_at"] = "2026-12-06T11:07:01Z"
    row = build_model_checkpoint_audit(data)["rows"][0]
    assert row["raw_forecast_c"] == 12
    assert row["receipt_after_recorded_at"] is True
    assert row["receipt_after_checkpoint_at"] is True
    assert row["full_champion_replay_ready"] is False


def calculation():
    as_of = datetime(2026, 12, 6, 11, tzinfo=timezone.utc)
    forecasts, actuals = [], []
    for days in range(1, 7):
        target = as_of.date() - timedelta(days=days)
        actuals.append({"airport": "LEMD", "target_date": target,
                        "max_temp_c": 10.0, "source": "stored-metar-station"})
        for model, error in [("gfs_global", -1.0), ("ecmwf_ifs025", 0.5)]:
            forecasts.append({"airport": "LEMD", "target_date": target, "model": model,
                              "run_at": datetime.combine(target - timedelta(days=1), datetime.min.time(), timezone.utc),
                              "max_temp_c": 10 + error, "source": "open-meteo", "horizon": "D-1"})
    for model, value in [("gfs_global", 12.0), ("ecmwf_ifs025", 11.0)]:
        forecasts.append({"airport": "LEMD", "target_date": as_of.date(), "model": model,
                          "run_at": as_of - timedelta(minutes=10), "max_temp_c": value,
                          "source": "open-meteo", "horizon": "Live"})
    forecasts, actuals = pd.DataFrame(forecasts), pd.DataFrame(actuals)
    result = build_live_nowcast(forecasts=forecasts, actuals=actuals,
                               observations=pd.DataFrame(), hourly=pd.DataFrame(), markets=pd.DataFrame(),
                               timezone_name="Europe/Madrid", target=as_of.date(), as_of=as_of,
                               _build_challengers=False)
    sample, _ = station_calibration_sample(score_frame(fixed_d1_training_sample(forecasts, "Europe/Madrid"), actuals))
    return result, sample, as_of


def test_capture_exports_real_engine_parameters_and_training_without_mutation():
    result, sample, as_of = calculation()
    before = result.current.copy(deep=True)
    rows = capture_calibration_rows(result, target=as_of.date(), captured_at=as_of,
                                    calibration_scored=sample, checkpoint="First Live @12:00")
    gfs = next(r for r in rows if r["model"] == "gfs_global")
    assert gfs["applied_bias_c"] == pytest.approx(-1 / 3)
    assert gfs["temperature_adjustment_c"] == pytest.approx(1 / 3)
    assert gfs["corrected_forecast_c"] == pytest.approx(12 + 1 / 3)
    assert gfs["training_n"] == 6 and len(gfs["training_sample_sha256"]) == 64
    assert (gfs["training_start"], gfs["training_end"]) == ("2026-11-30", "2026-12-05")
    assert sum(r["weight"] for r in rows) == pytest.approx(1)
    assert gfs["causal_training_availability_certified"] is False
    pd.testing.assert_frame_equal(before, result.current)


def test_capture_rejects_wrong_fit_and_future_training():
    result, sample, as_of = calculation()
    wrong = sample.copy()
    wrong["error"] += 1
    with pytest.raises(ValueError, match="bias"):
        capture_calibration_rows(result, target=as_of.date(), captured_at=as_of,
                                 calibration_scored=wrong, checkpoint="First")
    future = sample.copy()
    future["target_date"] = as_of.date()
    with pytest.raises(ValueError, match="window"):
        capture_calibration_rows(result, target=as_of.date(), captured_at=as_of,
                                 calibration_scored=future, checkpoint="First")


def test_cli_preserves_conflicts_and_missing_slots_instead_of_latest_wins(tmp_path):
    spec = importlib.util.spec_from_file_location("audit_cli", Path(__file__).parents[1] / "scripts/export_model_checkpoint_audit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import json
    a, b = payload(), deepcopy(payload())
    b["checkpoints"][0]["recorded_at"] = "2026-12-06T11:08:00Z"
    paths = [tmp_path / "a.json", tmp_path / "b.json"]
    for path, data in zip(paths, [a, b]):
        path.write_text(json.dumps(data))
    result = module.export_files(paths, start="2026-12-06", end="2026-12-06", output=tmp_path / "out")
    assert len(result["conflicting_checkpoints"]) == 1
    assert len(result["missing_checkpoints"]) == 3
    assert result["coverage"]["checkpoints"] == 0


def test_capture_can_record_true_zero_bias_with_no_training_unlike_historical_null():
    result, _, as_of = calculation()
    # Use the real engine again with only this target's raw current rows and no history.
    current = result.current[["airport", "model", "run_at", "target_date", "max_temp_c", "source", "horizon"]]
    result = build_live_nowcast(forecasts=current, actuals=pd.DataFrame(), observations=pd.DataFrame(),
                               hourly=pd.DataFrame(), markets=pd.DataFrame(), timezone_name="Europe/Madrid",
                               target=as_of.date(), as_of=as_of, _build_challengers=False)
    rows = capture_calibration_rows(result, target=as_of.date(), captured_at=as_of,
                                    calibration_scored=pd.DataFrame(), checkpoint="First")
    assert all(r["applied_bias_c"] == 0 and r["training_n"] == 0 for r in rows)
    assert all(r["training_start"] is None for r in rows)
