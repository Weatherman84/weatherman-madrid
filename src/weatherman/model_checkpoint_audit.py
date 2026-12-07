"""Read-only model lineage; never infer historical applied parameters from today's fit."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import hashlib
import json
import math
from typing import Any

SCHEMA_VERSION = "madrid-model-checkpoint-audit-v1"
CALIBRATION_FIELDS = (
    "historical_shrunk_bias_c", "applied_bias_c", "temperature_adjustment_c",
    "corrected_forecast_c", "performance_weight", "outlier_multiplier",
    "regime_weight_multiplier", "weight", "training_start", "training_end",
    "training_n", "training_sample_sha256",
)


def _timestamp(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result if result.tzinfo else None
    except (ValueError, TypeError):
        return None


def _same_time(left: Any, right: Any) -> bool:
    a, b = _timestamp(left), _timestamp(right)
    return a is not None and b is not None and a == b


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _raw_receipt(checkpoint, source, candidates):
    """Require the actual stored fetch receipt, not just the physical model run."""
    receipt = _timestamp(source.get("fetched_at"))
    if receipt is None:
        return None, "missing_fetch_receipt", 0
    matched = [r for r in candidates
               if source.get("source") and r.get("source") == source["source"]
               and _same_time(r.get("model_run_at"), source.get("model_run_at"))
               and _same_time(r.get("fetched_at"), source.get("fetched_at"))
               and _same_time(r.get("available_at"), source.get("available_at"))]
    values = {r["max_temp_c"] for r in matched if _finite(r.get("max_temp_c"))}
    if not matched:
        return None, "source_receipt_not_in_export", 0
    if len(values) != 1 or any(not _finite(r.get("max_temp_c")) for r in matched):
        return None, "ambiguous_or_invalid_raw_values", len(matched)
    return float(next(iter(values))), "unique_stored_source_receipt", len(matched)


def build_model_checkpoint_audit(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("airport") != "LEMD":
        raise ValueError("Madrid-only audit")
    index = defaultdict(list)
    for forecast in payload.get("model_forecasts", []):
        index[forecast.get("target_date"), forecast.get("model")].append(forecast)
    rows = []
    for cp in payload.get("checkpoints", []):
        sources = defaultdict(list)
        for source in cp.get("source_provenance", []):
            sources[str(source.get("model"))].append(source)
        models = sorted(set(cp.get("expected_models", [])) | set(cp.get("used_models", []))
                        | set(sources))
        for model in models:
            entries = sources[model]
            source = entries[0] if len(entries) == 1 else {}
            selected = source.get("used_by_champion")
            if selected is None and model in cp.get("used_models", []):
                selected = True
            raw, raw_status, matches = _raw_receipt(
                cp, source, index[cp["target_date"], model])
            if len(entries) > 1:
                raw, raw_status = None, "ambiguous_source_provenance"
            elif not entries:
                raw, raw_status = None, "no_stored_source_provenance"
            target = date.fromisoformat(cp["target_date"])
            row = {
                "airport": "LEMD", "target_date": cp["target_date"],
                "checkpoint": cp["checkpoint"], "checkpoint_at": cp.get("checkpoint_at"),
                "captured_at": cp.get("captured_at"), "recorded_at": cp.get("recorded_at"),
                "checkpoint_status": cp.get("checkpoint_status"),
                "checkpoint_reconstructed": cp.get("checkpoint_reconstructed"),
                "model": model, "used_by_champion": selected,
                "selection_status": source.get("selection_status"),
                "exclusion_reason": source.get("exclusion_reason"),
                "freshness_state": source.get("freshness_state"),
                "source": source.get("source"), "model_run_at": source.get("model_run_at"),
                "source_available_at": source.get("available_at"),
                "source_fetched_at": source.get("fetched_at"),
                "raw_forecast_c": raw, "raw_status": raw_status, "raw_matching_rows": matches,
                "receipt_after_recorded_at": (
                    _timestamp(source["fetched_at"]) > _timestamp(cp["recorded_at"])
                    if _timestamp(source.get("fetched_at")) and _timestamp(cp.get("recorded_at"))
                    else None),
                "receipt_after_checkpoint_at": (
                    _timestamp(source["fetched_at"]) > _timestamp(cp["checkpoint_at"])
                    if _timestamp(source.get("fetched_at")) and _timestamp(cp.get("checkpoint_at"))
                    else None),
                "provider_available_by_checkpoint": (
                    _timestamp(source["available_at"]) <= _timestamp(cp["checkpoint_at"])
                    if _timestamp(source.get("available_at")) and _timestamp(cp.get("checkpoint_at"))
                    else None),
                **{field: None for field in CALIBRATION_FIELDS},
                "calibration_status": "not_recorded_per_model_in_historical_checkpoint",
                # Policy is separate from the unknown actual observed sample boundaries.
                "training_policy_start": (target - timedelta(days=90)).isoformat(),
                "training_policy_end_exclusive": target.isoformat(),
                "training_policy": "fixed_D-1_20:00_Madrid_station_preferred_n_over_n_plus_12",
                "full_champion_replay_ready": False,
            }
            rows.append(row)
    return {
        "schema_version": SCHEMA_VERSION, "research_only": True,
        "automatic_promotion": False, "automatic_execution": False,
        "writes_production_database": False, "database_queries_executed": 0,
        "classification": "historical_stored_lineage_with_explicit_calibration_gaps",
        "bias_sign_convention": "corrected_forecast_c = raw_forecast_c - applied_bias_c",
        "rows": rows,
        "coverage": {
            "checkpoints": len(payload.get("checkpoints", [])), "model_checkpoint_rows": len(rows),
            "used_model_rows": sum(r["used_by_champion"] is True for r in rows),
            "raw_receipt_verified_rows": sum(r["raw_forecast_c"] is not None for r in rows),
            "calibration_recorded_rows": 0,
            "raw_status_counts": dict(Counter(r["raw_status"] for r in rows)),
        },
        "comparison_status": "blocked_missing_applied_calibration_and_complete_causal_replay_inputs",
    }


def capture_calibration_rows(nowcast, *, target: date, captured_at: datetime,
                             calibration_scored, checkpoint: str) -> list[dict[str, Any]]:
    """Format the SAME calculation's inputs, not a later refit.

    This is an opt-in producer contract, not an installed collector hook. The
    caller must supply the actual station-filtered calibration sample from the
    calculation. Validate its bias against the values returned by the engine.
    No database or engine mutation takes place here.
    """
    from .analytics import model_metrics, model_weight_map

    if captured_at.tzinfo is None:
        raise ValueError("timezone-aware capture required")
    sample = calibration_scored.copy()
    if not sample.empty:
        import pandas as pd
        days = pd.to_datetime(sample.target_date).dt.date
        runs = pd.to_datetime(sample.run_at, utc=True, errors="coerce")
        if (days >= target).any() or (days < target - timedelta(days=90)).any():
            raise ValueError("training outside the actual engine window")
        if runs.isna().any() or (runs > captured_at).any():
            raise ValueError("training run not known at capture")
    metrics = {str(r.model): r for r in model_metrics(sample).itertuples()}
    performance = model_weight_map(sample)
    fallback = 1.0
    if performance:
        import statistics
        fallback = statistics.median(performance.values())
    rows = []
    current = nowcast.current
    for column in ("max_temp_c", "historical_d1_bias", "d1_bias", "corrected_max",
                   "performance_weight", "outlier_multiplier", "regime_weight_multiplier", "model_weight"):
        if not all(_finite(value) for value in current[column]):
            raise ValueError("nonfinite model calibration")
    if (current.model_weight < 0).any():
        raise ValueError("negative model weights")
    if "airport" in current and set(current.airport) != {"LEMD"}:
        raise ValueError("Madrid-only audit")
    if current.model.duplicated().any():
        raise ValueError("duplicate selected model")
    if not math.isclose(float(current.model_weight.sum()), 1.0, abs_tol=1e-9):
        raise ValueError("weights must normalize to one")
    unnormalized = current.performance_weight * current.outlier_multiplier * current.regime_weight_multiplier
    if float(unnormalized.sum()) <= 0 or any(
            not math.isclose(float(expected), float(actual), abs_tol=1e-9)
            for expected, actual in zip(unnormalized / unnormalized.sum(), current.model_weight)):
        raise ValueError("weight decomposition does not reconcile")
    for item in current.to_dict("records"):
        model = str(item["model"])
        metric = metrics.get(model)
        bias = float(metric.bias) * float(metric.n) / (float(metric.n) + 12) if metric else 0.0
        if not math.isclose(bias, float(item["historical_d1_bias"]), abs_tol=1e-9):
            raise ValueError("sample does not reproduce the applied historical bias")
        if not math.isclose(performance.get(model, fallback),
                            float(item["performance_weight"]), abs_tol=1e-9):
            raise ValueError("sample does not reproduce the performance weight")
        training = sample[sample.model.astype(str) == model] if not sample.empty else sample
        training_records = training.to_dict("records")
        if training_records:
            import pandas as pd
            training_records = [
                {key: None if pd.isna(value) else value for key, value in record.items()}
                for record in training_records
            ]
        # Dates and remaining values retained for auditing, not just a window label.
        serialized = json.dumps(training_records, default=str, sort_keys=True, allow_nan=False)
        dates = sorted(str(value)[:10] for value in training.target_date) if not training.empty else []
        raw, applied = float(item["max_temp_c"]), float(item["d1_bias"])
        if not math.isclose(raw - applied, float(item["corrected_max"]), abs_tol=1e-9):
            raise ValueError("inconsistent corrected forecast")
        rows.append({
            "airport": "LEMD", "target_date": target.isoformat(), "checkpoint": checkpoint,
            "captured_at": captured_at.isoformat(), "model": model,
            "source": item.get("source"),
            **{key: str(item[key]) if item.get(key) is not None else None
               for key in ("run_at", "model_run_at", "available_at", "fetched_at")},
            "raw_forecast_c": raw, "historical_shrunk_bias_c": bias,
            "applied_bias_c": applied, "temperature_adjustment_c": -applied,
            "corrected_forecast_c": float(item["corrected_max"]),
            "performance_weight": float(item["performance_weight"]),
            "outlier_multiplier": float(item["outlier_multiplier"]),
            "regime_weight_multiplier": float(item["regime_weight_multiplier"]),
            "weight": float(item["model_weight"]),
            "training_start": dates[0] if dates else None,
            "training_end": dates[-1] if dates else None, "training_n": len(training),
            "training_sample_sha256": hashlib.sha256(serialized.encode()).hexdigest(),
            "training_sample": json.loads(serialized),
            "calibration_status": "same_calculation_sample_values_reconciled",
            "causal_training_availability_certified": False,
        })
    # Parameters may reconcile while historical actual availability remains unknown.
    return rows
