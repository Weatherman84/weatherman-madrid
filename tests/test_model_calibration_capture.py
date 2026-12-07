from datetime import datetime, timedelta, timezone
import gzip
import json
import sys

import pandas as pd
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from weatherman.catalog import trading_airports
from weatherman.db import Base, ForecastSnapshot
from weatherman.model_calibration_capture import ModelCalibrationCapture, digest, validate_receipt
from weatherman.service import _record_forecast_snapshot, build_current_live_nowcast


def inputs():
    captured = datetime(2026, 12, 8, 11, tzinfo=timezone.utc)
    rows = []
    actuals = []
    for days in range(1, 7):
        target = captured.date() - timedelta(days=days)
        actuals.append(dict(airport="LEMD", target_date=target, max_temp_c=10.0, source="stored-metar-station"))
        for model, error in [("gfs_global", -1), ("ecmwf_ifs025", 0.5)]:
            rows.append(dict(airport="LEMD", model=model, target_date=target, max_temp_c=10+error,
                             run_at=captured-timedelta(days=days+1), source="open-meteo", horizon="D-1"))
    for model, maximum in [("gfs_global", 12), ("ecmwf_ifs025", 11)]:
        rows.append(dict(airport="LEMD", model=model, target_date=captured.date(), max_temp_c=maximum,
                         run_at=captured-timedelta(minutes=10), source="open-meteo", horizon="Live"))
    return dict(airport=trading_airports()["LEMD"], target=captured.date(), captured_at=captured,
                forecasts=pd.DataFrame(rows), actuals=pd.DataFrame(actuals), observations=pd.DataFrame(),
                hourly=pd.DataFrame(), markets=pd.DataFrame(), tafs=pd.DataFrame(),
                snapshots=pd.DataFrame(), variants=pd.DataFrame())


def metadata(captured):
    return dict(checkpoint_label="First Live @12:00", checkpoint_at=captured,
                checkpoint_recorded_at=captured+timedelta(minutes=7),
                checkpoint_status="scheduled-causal", checkpoint_reconstructed=False)


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def record(session, nowcast, data, **extra):
    return _record_forecast_snapshot(session, "LEMD", data["airport"], data["target"],
                                     data["captured_at"], nowcast,
                                     checkpoint_metadata={**metadata(data["captured_at"]), **extra})


def test_actual_canonical_calculation_record_and_commit_are_connected_without_changed_forecast(session, tmp_path):
    data = inputs()
    baseline = build_current_live_nowcast(**data)
    trace = sys.gettrace()
    with ModelCalibrationCapture() as capture:
        actual = build_current_live_nowcast(**data)
        assert actual.probabilities == baseline.probabilities
        pd.testing.assert_frame_equal(actual.current, baseline.current)
        assert actual.final_forecast_mean == baseline.final_forecast_mean
        assert record(session, actual, data) == 1
        assert not capture.committed  # upsert savepoint commit is not a root commit
        session.commit()
    assert sys.gettrace() is trace
    assert not capture.errors
    assert len(capture.committed) == 1
    receipt = validate_receipt(capture.committed[0])
    gfs = next(r for r in receipt['calculation']['model_rows'] if r['model'] == 'gfs_global')
    assert gfs['training_n'] == 6 and gfs['applied_bias_c'] == pytest.approx(-1/3)
    saved = session.scalar(select(ForecastSnapshot))
    assert saved.final_forecast_c == receipt['calculation']['champion']['forecast_c']
    assert receipt['calculation']['champion']['bucket_probabilities'] == {str(k): v for k,v in actual.probabilities.items()}
    summary = capture.write(tmp_path/'audit.json')
    assert summary['committed_checkpoints'] == 1 and summary['replay_bundles'] == 1
    replay = next((tmp_path/'madrid-model-calibration-replays').glob('*.json.gz'))
    bundle = json.loads(gzip.decompress(replay.read_bytes()))
    assert replay.stem.split('.')[0] == digest(bundle)
    assert bundle['inputs']['forecasts']['records']
    assert 'session' not in bundle['inputs']


def test_root_rollback_and_uncommitted_close_never_create_receipts(session):
    data = inputs()
    with ModelCalibrationCapture() as capture:
        actual = build_current_live_nowcast(**data)
        record(session, actual, data)
        session.rollback()
    assert not capture.committed and capture._discarded == 1
    with ModelCalibrationCapture() as capture:
        actual = build_current_live_nowcast(**data)
        record(session, actual, data)
    assert not capture.committed and capture._discarded == 1


def test_outer_savepoint_rollback_cannot_be_confirmed_by_later_root_commit(session):
    data = inputs()
    with ModelCalibrationCapture() as capture:
        actual = build_current_live_nowcast(**data)
        savepoint = session.begin_nested()
        record(session, actual, data)
        savepoint.rollback()
        session.commit()
    assert not capture.committed and capture._discarded == 1


def test_observer_supports_multiple_commits_on_same_session_without_duplicate_listeners(session):
    data = inputs()
    with ModelCalibrationCapture() as capture:
        actual = build_current_live_nowcast(**data)
        record(session, actual, data)
        session.commit()
        record(session, actual, data)
        session.commit()
    assert len(capture.committed) == 2
    assert capture.committed[0]['receipt_id'] == capture.committed[1]['receipt_id']
    assert not capture.errors


def test_observer_ignores_reconstructed_and_manual_snapshots(session):
    data = inputs()
    with ModelCalibrationCapture() as capture:
        actual = build_current_live_nowcast(**data)
        record(session, actual, data, checkpoint_reconstructed=True, checkpoint_status='reconstructed-causal')
        session.commit()
    assert not capture.committed


def test_failed_audit_serialization_does_not_change_forecast_or_snapshot(session, monkeypatch):
    import weatherman.model_calibration_capture as module
    def broken(*args, **kwargs):
        raise ValueError('sensitive details must not be logged')
    monkeypatch.setattr(module, 'capture_calibration_rows', broken)
    data = inputs()
    with ModelCalibrationCapture() as capture:
        result = build_current_live_nowcast(**data)
        assert result is not None
        assert record(session, result, data) == 1
        session.commit()
    assert session.scalar(select(ForecastSnapshot)) is not None
    assert capture.errors and not capture.committed
    assert 'sensitive' not in json.dumps(capture.errors)


def test_existing_tracer_is_preserved_and_capture_reports_install_block(monkeypatch):
    def existing(*args):
        return None
    monkeypatch.setattr(sys, 'gettrace', lambda: existing)
    with ModelCalibrationCapture() as capture:
        pass
    assert capture.errors == [{'stage':'install', 'error_class':'ExistingTracer'}]


def test_source_guard_disables_unknown_engine_without_installing_trace(monkeypatch):
    import weatherman.model_calibration_capture as module
    monkeypatch.setitem(module.SOURCE_SHA256, 'nowcast', '0'*64)
    original = sys.gettrace()
    with ModelCalibrationCapture() as capture:
        assert sys.gettrace() is original
    assert capture.errors[0]['error_class'] == 'UnsupportedEngineSource'


def test_replay_bundle_reproduces_the_complete_canonical_champion(session, tmp_path):
    data = inputs()
    with ModelCalibrationCapture() as capture:
        result = build_current_live_nowcast(**data)
        record(session, result, data)
        session.commit()
    capture.write(tmp_path/'audit.json')
    bundle = next(iter(capture.replay_bundles.values()))
    from weatherman.model_calibration_capture import restore_replay_inputs
    restored = restore_replay_inputs(bundle)
    replay = build_current_live_nowcast(**restored)
    assert replay.probabilities == result.probabilities
    assert replay.final_forecast_mean == result.final_forecast_mean
    assert replay.model_weights == result.model_weights


def test_committed_sidecar_roundtrip_reaches_daily_export_and_offline_csv(session, tmp_path, monkeypatch):
    import weatherman.daily_analysis_export as daily
    from weatherman.model_calibration_public import append_capture, expand_journal
    from weatherman.model_checkpoint_audit import build_model_checkpoint_audit
    from weatherman.service import _record_forecast_variants
    monkeypatch.setattr(daily, '_aemet_physical_payload', lambda *args: {'status': 'unconfigured'})
    data = inputs()
    with ModelCalibrationCapture() as capture:
        result = build_current_live_nowcast(**data)
        record(session, result, data)
        _record_forecast_variants(session, 'LEMD', data['airport'], data['target'], data['captured_at'], result)
        session.commit()
    capture.write(tmp_path/'capture.json')
    append_capture(tmp_path/'store', json.loads((tmp_path/'capture.json').read_text()))
    journal = json.loads((tmp_path/'store/journal.json').read_text())
    assert len(expand_journal(journal)) == 1
    payload = daily.build_daily_analysis_export(session, generated_at=data['captured_at']+timedelta(minutes=30), days=1)
    payload['model_calibration_capture'] = journal
    audit = build_model_checkpoint_audit(payload)
    assert audit['coverage']['calibration_recorded_rows'] == 2
    assert audit['coverage']['actual_capture_checkpoints'] == 1
    assert len(audit['training_samples']) == 2
    gfs = next(r for r in audit['rows'] if r['model']=='gfs_global')
    assert gfs['raw_forecast_c'] == 12
    assert gfs['applied_bias_c'] == pytest.approx(-1/3)
    assert gfs['training_n'] == 6 and gfs['calibration_receipt_id']
    assert gfs['full_champion_replay_ready'] is False
    # Public data are immutable; a duplicate run cannot refresh their timestamp.
    old = (tmp_path/'store/journal.json').read_bytes()
    assert append_capture(tmp_path/'store', json.loads((tmp_path/'capture.json').read_text()))['added'] == 0
    assert (tmp_path/'store/journal.json').read_bytes() == old
    # A different Champion distribution must never receive this calibration.
    cp = payload['checkpoints'][0]
    champion = next(v for v in cp['champion_and_challengers'] if v['variant']=='Champion')
    champion['bucket_probabilities']['12'] += 0.01
    assert build_model_checkpoint_audit(payload)['coverage']['calibration_recorded_rows'] == 0


def test_public_journal_rejects_tampered_training_samples(session, tmp_path):
    from weatherman.model_calibration_public import append_capture, expand_journal
    data = inputs()
    with ModelCalibrationCapture() as capture:
        record(session, build_current_live_nowcast(**data), data)
        session.commit()
    capture.write(tmp_path/'capture.json')
    append_capture(tmp_path/'store', json.loads((tmp_path/'capture.json').read_text()))
    journal = json.loads((tmp_path/'store/journal.json').read_text())
    next(iter(journal['training_samples'].values()))[0]['error'] = 999
    with pytest.raises(ValueError):
        expand_journal(journal)


def test_collector_entrypoint_actually_writes_committed_audit_and_replay_files(session, tmp_path, monkeypatch):
    from scripts import run_madrid_collector_checked as checked
    import weatherman.collector as collector
    data = inputs()
    def run(*args, **kwargs):
        nowcast = build_current_live_nowcast(**data)
        record(session, nowcast, data)
        session.commit()
        return {'forecast_snapshots': 1}
    monkeypatch.setattr(collector, 'run_collector', run)
    monkeypatch.setattr(checked, 'prepare', lambda *args: {'status': 'not_due'})
    monkeypatch.setattr(checked, 'verify_current_checkpoint', lambda *args: {'status': 'recorded'})
    monkeypatch.setattr(sys, 'argv', ['collector'])
    monkeypatch.chdir(tmp_path)
    checked.main()
    payload = json.loads((tmp_path/'madrid-model-calibration-audit.json').read_text())
    assert len(payload['committed_receipts']) == 1
    assert payload['committed_receipts'][0]['status'] == 'root_transaction_committed'
    assert len(list((tmp_path/'madrid-model-calibration-replays').glob('*.json.gz'))) == 1
    health = json.loads((tmp_path/'madrid-checkpoint-health.json').read_text())
    assert health['model_calibration_capture']['committed_checkpoints'] == 1


def test_canonical_replay_retains_live_inputs_and_terminal_lock(session, tmp_path):
    from weatherman.analytics import DayStatus
    from weatherman.model_calibration_capture import restore_replay_inputs
    data = inputs()
    now = data['captured_at']
    data['observations'] = pd.DataFrame([
        dict(airport='LEMD', observed_at=now-timedelta(minutes=m), temp_c=8.0,
             dewpoint_c=7.0, wind_kph=2.0, wind_direction=0.0, cloud_cover=100.0)
        for m in (120, 60, 30, 0)])
    data['hourly'] = pd.DataFrame([
        dict(airport='LEMD', model=model, run_at=now-timedelta(minutes=10), valid_at=now+timedelta(hours=h),
             temp_c=9.0, dewpoint_c=7.0, wind_kph=2.0, wind_direction=0.0,
             cloud_cover=100.0, radiation_wm2=50.0, temp_850hpa_c=3.0)
        for model in ('gfs_global', 'ecmwf_ifs025') for h in (-2, -1, 0, 1, 2, 3)])
    data['prior_terminal_status'] = DayStatus('locked', 'Peak locked', True, 8, 8, 0.0, 'Prior causal lock')
    with ModelCalibrationCapture() as capture:
        result = build_current_live_nowcast(**data)
        record(session, result, data)
        session.commit()
    assert not capture.errors
    bundle = next(iter(capture.replay_bundles.values()))
    replay = build_current_live_nowcast(**restore_replay_inputs(bundle))
    assert replay.probabilities == result.probabilities
    assert replay.final_forecast_mean == result.final_forecast_mean
    assert replay.observed_max == 8.0
    assert replay.day_status.is_locked


def test_two_writes_to_same_snapshot_in_one_root_commit_count_only_final_write(session):
    data = inputs()
    with ModelCalibrationCapture() as capture:
        actual = build_current_live_nowcast(**data)
        record(session, actual, data)
        record(session, actual, data)
        session.commit()
    assert len(capture.committed) == 1 and capture._superseded == 1
