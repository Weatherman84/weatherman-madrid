"""Passive, source-pinned audit of actual engine returns and root DB commits.

No engine functions are replaced. Return-frame observation is scoped to the
collector's main thread and disabled before writing any artifacts. No additional
SQL or provider calls, and no audit data is written to the production database.
"""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timedelta, timezone
import gzip
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import sys
import weakref
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import event

from .model_checkpoint_audit import capture_calibration_rows

SOURCE_SHA256 = {
    "nowcast": "16ade77f1b6963dfc3e131db95d0eaaeda334b96fe5d57ddf2c219acf6ed1688",
    "service": "bd3d800b09e3ce837175edbe15d36e4485a48a74e0a6e8089b19228b7241aeba",
}
LABELS = {"D-1 Evening @20:00", "D0 Morning @09:00", "First Live @12:00", "Late Live @16:00"}
RECEIPT_SCHEMA = "madrid_model_calibration_receipt_v1"


def plain(value):
    if is_dataclass(value):
        return plain(asdict(value))
    if isinstance(value, pd.DataFrame):
        object_types = {}
        for column in value:
            entries = value[column].dropna().tolist()
            if entries and all(isinstance(v, date) and not isinstance(v, datetime) for v in entries):
                object_types[column] = "date"
            elif entries and value[column].dtype == object and all(isinstance(v, datetime) for v in entries):
                object_types[column] = "datetime"
        return {"dataframe_columns": list(value.columns),
                "dataframe_dtypes": {key: str(dtype) for key, dtype in value.dtypes.items()},
                "object_types": object_types, "records": plain(value.to_dict("records"))}
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list, set, frozenset)):
        return [plain(v) for v in value]
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if hasattr(value, "item"):
        return plain(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError("Unsupported replay value type")


def encoded(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def validate_receipt(receipt):
    core = receipt["calculation"]
    if (receipt.get("schema") != RECEIPT_SCHEMA or core.get("airport") != "LEMD"
            or core.get("checkpoint") not in LABELS
            or receipt.get("status") != "root_transaction_committed"
            or receipt.get("research_only") is not True
            or receipt.get("automatic_promotion") is not False
            or receipt.get("automatic_execution") is not False
            or receipt.get("receipt_id") != digest(core)
            or core.get("engine_source_sha256") != SOURCE_SHA256):
        raise ValueError("Invalid model calibration receipt")
    for row in core["model_rows"]:
        sample_hash = hashlib.sha256(json.dumps(
            row["training_sample"], sort_keys=True, allow_nan=False).encode()).hexdigest()
        if sample_hash != row["training_sample_sha256"]:
            raise ValueError("Invalid training sample hash")
    return receipt


class ModelCalibrationCapture:
    def __init__(self):
        self.committed = []
        self.errors = []
        self._calculations = {}
        self._pending = {}
        self._listeners = []
        self._watched_sessions = set()
        self._enabled = False
        self._discarded = 0
        self._superseded = 0
        self.replay_bundles = {}

    def _error(self, stage, exc):
        self.errors.append({"stage": stage, "error_class": type(exc).__name__})

    def __enter__(self):
        from . import nowcast, service
        self._original_trace = sys.gettrace()
        if self._original_trace is not None:
            self.errors.append({"stage": "install", "error_class": "ExistingTracer"})
            return self
        for name, module in (("nowcast", nowcast), ("service", service)):
            if hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest() != SOURCE_SHA256[name]:
                self.errors.append({"stage": "install", "error_class": "UnsupportedEngineSource"})
                return self
        self._engine = nowcast.build_live_nowcast.__code__
        self._canonical = service.build_current_live_nowcast.__code__
        self._snapshot = service._record_forecast_snapshot.__code__
        self._canonical_parameters = tuple(inspect.signature(service.build_current_live_nowcast).parameters)
        self._codes = {self._engine, self._canonical, self._snapshot}
        self._enabled = True
        sys.settrace(self._trace)
        return self

    def _trace(self, frame, event_name, arg):
        if event_name == "call" and frame.f_code in self._codes:
            frame.f_trace_lines = False
            return self._returned
        return None

    def _returned(self, frame, event_name, arg):
        if event_name != "return" or arg is None:
            return self._returned
        try:
            values = frame.f_locals
            if frame.f_code == self._engine:
                self._engine_return(values, arg)
            elif frame.f_code == self._canonical:
                self._canonical_return(values, arg)
            elif frame.f_code == self._snapshot:
                self._snapshot_return(values, arg)
        except Exception as exc:
            self._error("observe_return", exc)
        return self._returned

    def _engine_return(self, values, nowcast):
        local = values["as_of"].astimezone(ZoneInfo("Europe/Madrid"))
        expected = local.date() + timedelta(days=1) if local.hour == 20 else local.date()
        if (values.get("_disabled_factors") or nowcast.current.empty
                or local.hour not in {9, 12, 16, 20} or local.minute or local.second or local.microsecond
                or values["target"] != expected):
            return
        if set(nowcast.current.airport) != {"LEMD"}:
            return
        rows = capture_calibration_rows(nowcast, target=values["target"],
                                        captured_at=values["as_of"],
                                        calibration_scored=values["calibration_scored"], checkpoint="")
        key = id(nowcast.current)
        self._calculations[key] = {"current": weakref.ref(nowcast.current), "rows": rows,
                                  "completed_at": datetime.now(timezone.utc).isoformat()}

    def _lookup(self, nowcast):
        record = self._calculations.get(id(nowcast.current))
        return record if record and record["current"]() is nowcast.current else None

    def _canonical_return(self, values, nowcast):
        record = self._lookup(nowcast)
        if record is None:
            return
        # Capture the actual full canonical call, including data needed after the
        # model stage. DataFrame columns preserve empty-frame replay semantics.
        inputs = {key: values[key] for key in self._canonical_parameters}
        from .settings import settings
        bundle = {"schema": "madrid_canonical_replay_inputs_v1", "inputs": plain(inputs),
                  "effective_regime_memory_config": plain(values.get("memory_config", {})),
                  "runtime_settings": {key: plain(getattr(settings, key)) for key in (
                      "maximum_live_model_age_minutes", "regime_memory_auto_promotion_enabled",
                      "regime_memory_allow_promoted", "regime_memory_minimum_oos_days",
                      "regime_memory_oos_start_date")},
                  "engine_source_sha256": SOURCE_SHA256,
                  "causal_training_availability_certified": False}
        record["replay"] = bundle
        record["replay_sha256"] = digest(bundle)

    def _snapshot_return(self, values, written):
        row = values.get("row", {})
        if row.get("checkpoint_label") not in LABELS or values.get("code") != "LEMD":
            return
        if row.get("checkpoint_reconstructed") or row.get("checkpoint_status") != "scheduled-causal":
            return
        if written <= 0:
            raise ValueError("No snapshot write confirmed")
        nowcast = values["nowcast"]
        record = self._lookup(nowcast)
        if record is None:
            raise ValueError("Actual calculation sample missing")
        rows = [{**item, "checkpoint": row["checkpoint_label"]} for item in record["rows"]]
        if any(item["target_date"] != str(row["target_date"])
               or pd.Timestamp(item["captured_at"]) != pd.Timestamp(row["captured_at"])
               for item in rows):
            raise ValueError("Calculation and stored checkpoint do not match")
        core = {"airport": "LEMD", "target_date": str(row["target_date"]),
                "checkpoint": row["checkpoint_label"], "captured_at": plain(row["captured_at"]),
                "checkpoint_at": plain(row["checkpoint_at"]),
                "model_rows": rows, "engine_source_sha256": SOURCE_SHA256,
                "snapshot_signature": plain({key: row.get(key) for key in (
                    "raw_model_mean_c", "weighted_raw_c", "bias_corrected_c",
                    "bias_corrected_equal_c", "final_forecast_c", "final_spread_c", "used_models_json")}),
                "champion": {"forecast_c": nowcast.final_forecast_mean,
                             "spread_c": nowcast.final_forecast_spread,
                             "bucket_probabilities": plain(nowcast.probabilities)},
                "replay_inputs_sha256": record.get("replay_sha256")}
        receipt = {"schema": RECEIPT_SCHEMA, "receipt_id": digest(core), "calculation": core,
                   "research_only": True, "automatic_promotion": False, "automatic_execution": False,
                   "source_run_id": os.getenv("GITHUB_RUN_ID"),
                   "source_commit": os.getenv("GITHUB_SHA"),
                   "calculation_completed_at": record["completed_at"],
                   "checkpoint_recorded_at": plain(row.get("checkpoint_recorded_at"))}
        session = values["session"]
        if session not in self._watched_sessions:
            self._watched_sessions.add(session)
            for event_name, callback in (("after_commit", self._committed),
                                         ("after_rollback", self._rolled_back),
                                         ("after_soft_rollback", self._soft_rollback)):
                event.listen(session, event_name, callback)
                self._listeners.append((session, event_name, callback))
        transaction = session.get_nested_transaction() or session.get_transaction()
        ancestors = []
        while transaction is not None:
            ancestors.append(transaction)
            transaction = transaction.parent
        self._pending.setdefault(session, []).append((receipt, record.get("replay"), ancestors))

    def _committed(self, session):
        if session.in_nested_transaction():
            return
        last_writes = {}
        for entry in self._pending.pop(session, []):
            core = entry[0]["calculation"]
            key = (core["airport"], core["target_date"], core["captured_at"])
            if key in last_writes:
                self._superseded += 1
            last_writes[key] = entry
        for receipt, bundle, _ in last_writes.values():
            receipt["status"] = "root_transaction_committed"
            receipt["commit_confirmed_at"] = datetime.now(timezone.utc).isoformat()
            self.committed.append(receipt)
            if bundle is not None:
                self.replay_bundles[receipt["calculation"]["replay_inputs_sha256"]] = bundle

    def _rolled_back(self, session):
        # Savepoint failure does not invalidate already staged sibling writes.
        if not session.in_nested_transaction():
            self._discarded += len(self._pending.pop(session, []))

    def _soft_rollback(self, session, previous_transaction):
        retained = []
        for entry in self._pending.get(session, []):
            if previous_transaction in entry[2]:
                self._discarded += 1
            else:
                retained.append(entry)
        self._pending[session] = retained

    def __exit__(self, *_):
        if self._enabled:
            sys.settrace(self._original_trace)
        for session, event_name, callback in self._listeners:
            event.remove(session, event_name, callback)
        self._discarded += sum(map(len, self._pending.values()))
        self._pending.clear()
        self._watched_sessions.clear()
        self._calculations.clear()

    def write(self, path: Path):
        from .daily_analysis_export import _sanitize_public_value, write_export
        replay_dir = path.parent / "madrid-model-calibration-replays"
        for sha, bundle in self.replay_bundles.items():
            # Refuse sanitization that would change the exact replay artifact.
            from .daily_analysis_export import assert_export_safe
            assert_export_safe(bundle)
            if _sanitize_public_value(bundle) != bundle:
                self.errors.append({"stage": "replay", "error_class": "UnsafeReplayPayload"})
                continue
            replay_dir.mkdir(parents=True, exist_ok=True)
            (replay_dir / (sha + ".json.gz")).write_bytes(gzip.compress(encoded(bundle), mtime=0))
        for receipt in self.committed:
            validate_receipt(receipt)
        payload = {"schema": "madrid_model_calibration_capture_v1", "airport": "LEMD",
                   "research_only": True, "automatic_promotion": False, "automatic_execution": False,
                   "contains_credentials": False, "writes_production_database": False,
                   "additional_database_queries": 0, "status": "capture_error" if self.errors else "observed",
                   "generated_at": datetime.now(timezone.utc).isoformat(),
                   "committed_receipts": self.committed, "errors": self.errors,
                   "discarded_uncommitted_receipts": self._discarded,
                   "superseded_in_same_transaction": self._superseded}
        if _sanitize_public_value(payload) != payload:
            raise ValueError("Unsafe calibration capture payload")
        write_export(path, payload)
        return {"status": payload["status"], "committed_checkpoints": len({(r["calculation"]["target_date"], r["calculation"]["checkpoint"])
                                               for r in self.committed}),
                "committed_receipts": len(self.committed),
                "replay_bundles": len(self.replay_bundles), "discarded_uncommitted": self._discarded,
                "errors": self.errors}


def restore_replay_inputs(bundle):
    """Restore recorded input types; refuse a different ambient engine configuration."""
    from .analytics import DayStatus
    from .settings import settings
    from . import nowcast, service
    for name, module in (("nowcast", nowcast), ("service", service)):
        if hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest() != SOURCE_SHA256[name]:
            raise ValueError("Replay engine source differs from the frozen source")
    if (bundle.get("schema") != "madrid_canonical_replay_inputs_v1"
            or bundle.get("engine_source_sha256") != SOURCE_SHA256):
        raise ValueError("Unsupported canonical replay bundle")
    for key, recorded in bundle["runtime_settings"].items():
        if plain(getattr(settings, key)) != recorded:
            raise ValueError("Replay runtime settings differ; use an isolated matching environment")
    inputs = dict(bundle["inputs"])
    for key in ("forecasts", "actuals", "observations", "hourly", "markets", "tafs", "snapshots", "variants"):
        value = inputs[key]
        frame = pd.DataFrame(value["records"], columns=value["dataframe_columns"])
        for column, dtype in value["dataframe_dtypes"].items():
            kind = value["object_types"].get(column)
            if kind == "date":
                frame[column] = frame[column].map(lambda v: date.fromisoformat(v) if v else None)
            elif kind == "datetime":
                frame[column] = frame[column].map(lambda v: datetime.fromisoformat(v) if v else None)
            elif dtype.startswith("datetime64"):
                frame[column] = pd.to_datetime(frame[column], utc=True)
                if ", " in dtype:
                    frame[column] = frame[column].dt.tz_convert(dtype.split(", ", 1)[1].rstrip("]"))
                else:
                    frame[column] = frame[column].dt.tz_localize(None)
            elif dtype != "object":
                frame[column] = frame[column].astype(dtype)
        inputs[key] = frame
    inputs["target"] = date.fromisoformat(inputs["target"])
    inputs["captured_at"] = datetime.fromisoformat(inputs["captured_at"])
    if inputs["prior_terminal_status"] is not None:
        inputs["prior_terminal_status"] = DayStatus(**inputs["prior_terminal_status"])
    return inputs
