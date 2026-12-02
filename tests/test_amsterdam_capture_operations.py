from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from scripts.amsterdam_capture_gate import due
from weatherman.opportunity_capture import CAPTURE_PROTOCOL_SHA256, _write_once
from weatherman.opportunity_capture_operations import create_day_plan, run_collection


@pytest.fixture
def active_store(tmp_path):
    (tmp_path/'activation.json').write_text(json.dumps({
        'enabled': True, 'airport': 'EHAM', 'automatic_collection': True,
        'activated_at': '2026-12-02T21:40:00+00:00', 'first_target_date': '2026-12-03',
        'research_only': True, 'automatic_execution': False, 'automatic_promotion': False,
        'capture_protocol_sha256': CAPTURE_PROTOCOL_SHA256}))
    return tmp_path


def plan_inputs(now):
    feed = {'generated_at': now.isoformat(), 'contains_outcomes': False, 'research_only': True,
            'peak_history': {'EHAM': []}}
    metars = [{'observed_at': now-timedelta(minutes=20), 'temp_c': 11, 'raw': 'EHAM 030740Z CAVOK'}]
    return feed, metars


def test_activation_after_windows_does_not_invent_previous_forecasts(active_store):
    now = datetime(2026, 12, 2, 22, tzinfo=timezone.utc)
    def forbidden(*args, **kwargs):
        pytest.fail('No weather or market source before first target date')
    result = run_collection(active_store, clock=lambda: now, feed_loader=forbidden, metar_fetcher=forbidden, capture=forbidden)
    assert result['status'] == 'ARMED' and result['recorded_slots'] == result['scored_oos_days'] == 0
    assert not list((active_store/'predictions').glob('*'))
    assert not due(active_store, now)


def test_daily_plan_is_fixed_and_successful_job_is_not_a_recorded_forecast(active_store):
    now = datetime(2026, 12, 3, 8, tzinfo=timezone.utc)
    feed, metars = plan_inputs(now)
    assert due(active_store, now)  # Missing day plan must be established before windows.
    result = run_collection(active_store, clock=lambda: now, feed_loader=lambda: feed,
                            metar_fetcher=lambda *a, **k: metars)
    path = active_store/'plans/2026-12-03.json'
    first = path.read_bytes()
    plan = json.loads(first)
    assert len(plan['slots']) == result['pending_slots'] == 4 and plan['created_before_first_window']
    now = datetime.fromisoformat(plan['slots'][0]['checkpoint_utc'])
    assert due(active_store, now)
    result = run_collection(active_store, clock=lambda: now,
                            feed_loader=lambda: pytest.fail('Do not replace a frozen daily plan'),
                            capture=lambda *a, **k: {'status': 'paired_weather_prediction', 'trades': 0})
    assert path.read_bytes() == first
    assert result['recorded_slots'] == 0 and result['distinct_qualifying_eham_days'] == 0
    assert result['scored_oos_days'] == 0
    now += timedelta(hours=8)
    result = run_collection(active_store, clock=lambda: now)
    assert result['missed_slots'] == 4 and result['recorded_slots'] == 0


def test_whole_missing_days_remain_in_coverage_denominator(active_store):
    now = datetime(2026, 12, 5, 8, tzinfo=timezone.utc)
    def fail():
        raise TimeoutError('No feed')
    result = run_collection(active_store, clock=lambda: now, feed_loader=fail)
    assert result['last_operation']['status'] == 'collection_error'
    assert result['missing_plan_days'] == ['2026-12-03', '2026-12-04']
    assert result['missing_plan_expected_slots'] == 8
    assert result['inventory']['paired_predictions'] == result['scored_oos_days'] == 0
    assert len(list((active_store/'operations').glob('*.json'))) == 1


def test_future_source_never_becomes_a_day_plan(active_store):
    now = datetime(2026, 12, 3, 8, tzinfo=timezone.utc)
    feed, metars = plan_inputs(now)
    feed['generated_at'] = (now+timedelta(seconds=1)).isoformat()
    with pytest.raises(ValueError, match='Unsafe'):
        create_day_plan(active_store, now, feed, metars)
    assert not (active_store/'plans').exists()


def test_append_only_plan_and_disabled_activation_are_enforced(active_store):
    now = datetime(2026, 12, 3, 8, tzinfo=timezone.utc)
    feed, metars = plan_inputs(now)
    create_day_plan(active_store, now, feed, metars)
    with pytest.raises(FileExistsError):
        create_day_plan(active_store, now, feed, metars)
    path = active_store/'activation.json'
    activation = json.loads(path.read_text())
    activation['automatic_execution'] = True
    path.write_text(json.dumps(activation))
    with pytest.raises(ValueError, match='Unsafe'):
        run_collection(active_store, clock=lambda: now)


def test_data_workflow_only_publishes_separate_evidence_and_preserves_failures():
    root = Path(__file__).resolve().parents[1]
    body = (root/'.github/workflows/amsterdam-anchor-shadow.yml').read_text()
    assert 'ref: amsterdam-anchor-shadow-data' in body
    assert 'HEAD:amsterdam-anchor-shadow-data' in body
    assert 'continue-on-error: true' in body and 'if: always()' in body
    assert 'Refusing to replace previous evidence' in body
    assert 'DATABASE_URL' not in body and 'wrangler deploy' not in body


def test_duplicate_gate_requires_existing_actual_prediction(active_store):
    now = datetime(2026, 12, 3, 8, tzinfo=timezone.utc)
    feed, metars = plan_inputs(now)
    plan = create_day_plan(active_store, now, feed, metars)
    now = datetime.fromisoformat(plan['slots'][0]['checkpoint_utc'])
    assert due(active_store, now)
    _write_once(active_store/'predictions/first.json', {'target_date': '2026-12-03',
                'status': 'paired_weather_prediction', 'quality_reasons': [],
                'baseline': {'checkpoint': plan['slots'][0]['checkpoint']}})
    assert not due(active_store, now)
