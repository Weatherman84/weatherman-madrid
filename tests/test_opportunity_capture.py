from copy import deepcopy
from datetime import date, datetime, timedelta
import json

import pytest

from weatherman.opportunity_capture import (
    CAPTURE_PROTOCOL, CAPTURE_PROTOCOL_SHA256, aligned_temperature_diagnostic,
    capture_coverage, capture_once, expected_hours, verify_capture_definition,
)
from weatherman.opportunity_feed import load_calibration_seed, load_peak_seed
from weatherman.opportunity_scanner import (
    canonical_hash, checkpoint_schedule, expected_peak_time, load_airport_config,
)
from weatherman.providers import polymarket_event_slug


@pytest.fixture
def sources():
    target = date(2026, 12, 2)
    config = load_airport_config()['airports']['EHAM']
    peak = expected_peak_time(load_peak_seed()['airports']['EHAM'], target, config['timezone'])
    schedule = checkpoint_schedule(peak['expected_peak_local'])
    now = datetime.fromisoformat(schedule[2]['checkpoint_utc'])
    data = {}
    for model in load_airport_config()['common_models']:
        data[model] = [{'model': model, 'valid_at': at, 'run_at': at-timedelta(hours=24),
                        'fetched_at': now-timedelta(seconds=10), 'temp_c': 11+min(i, 13)*.2,
                        'cloud_cover': 20, 'wind_kph': 8}
                       for i, at in enumerate(expected_hours(target))]
    temp = min(data['gfs_global'], key=lambda r: abs((r['valid_at']-now).total_seconds()))['temp_c']
    metars = [{'observed_at': now-timedelta(minutes=20+30*i), 'temp_c': temp+.2-.2*i,
               'raw': 'EHAM 021225Z 24004KT CAVOK 13/08 Q1018'} for i in range(3)]
    tokens = ['yes'+str(i) for i in range(10, 17)]
    event = {'slug': polymarket_event_slug(config, target), 'description': 'EHAM routine METAR station',
             'markets': [{'id': str(i), 'outcomes': '["Yes", "No"]', 'clobTokenIds': [t, 'no'+t],
                          'groupItemTitle': str(i)+'°C', 'closed': False, 'active': True,
                          'acceptingOrders': True, 'feesEnabled': True}
                         for i, t in zip(range(10, 17), tokens)]}
    books = [{'asset_id': token, 'timestamp': str(int(now.timestamp()*1000)),
              'asks': [{'price': '.4', 'size': '10'}],
              'bids': [{'price': '.35', 'size': '10'}], 'min_order_size': '1'} for token in tokens]
    return {'now': now, 'models': data, 'metars': metars, 'event': event, 'books': books}


def run(sources, store, **overrides):
    return capture_once(store, clock=lambda: sources['now'],
        forecast_fetcher=lambda config, model, target: deepcopy(sources['models'][model]),
        metar_fetcher=lambda icao, hours: deepcopy(sources['metars']),
        event_fetcher=overrides.pop('event_fetcher', lambda config, target: deepcopy(sources['event'])),
        book_fetcher=overrides.pop('book_fetcher', lambda tokens: deepcopy(sources['books'])),
        fee_fetcher=overrides.pop('fee_fetcher', lambda token: {'base_fee': 100}), **overrides)


def test_weather_is_sealed_before_prices_and_original_input_is_preserved(sources, tmp_path):
    def event_fetcher(config, target):
        # If this assertion fails, _receive returns an error and there are no quotes.
        assert len(list((tmp_path/'predictions').glob('*.json'))) == 1
        return sources['event']
    result = run(sources, tmp_path, event_fetcher=event_fetcher)
    assert result['status'] == 'paired_weather_prediction' and result['quotes'] == 7
    pair = json.loads(next((tmp_path/'predictions').glob('*.json')).read_text())
    digest = pair.pop('record_sha256')
    assert digest == canonical_hash(pair)
    assert pair['baseline_input_sha256'] == canonical_hash(pair['baseline'])
    assert pair['weather_sources_sha256'] == canonical_hash(pair['sources'])
    assert pair['capture_protocol_sha256'] == CAPTURE_PROTOCOL_SHA256
    assert pair['baseline']['distribution_sigma_c'] == pair['candidate']['distribution_sigma_c']
    assert pair['alignment_diagnostic']['available'] and not pair['alignment_diagnostic']['used_by_candidate']
    assert len(pair['sources']['gfs_global']['data']) == 24
    assert all(r['raw'].startswith('EHAM ') for r in pair['sources']['metar']['data'])
    assert pair['production_database_queries'] == pair['trades'] == 0
    quotes = json.loads(next((tmp_path/'markets').glob('*.json')).read_text())
    assert all(q['market_data_complete'] for q in quotes['quotes'])
    assert all(q['book_analysis']['one_dollar_depth_sufficient'] for q in quotes['quotes'])
    assert all(q['book_analysis']['one_dollar_meets_minimum_size'] for q in quotes['quotes'])
    assert quotes['net_pnl_usd'] is None and not quotes['verified_fee_formula']
    assert not quotes['fills_confirmed'] and not quotes['automatic_execution']
    coverage = capture_coverage(tmp_path)
    assert coverage['paired_predictions'] == coverage['unique_eham_recorded_days'] == 1
    assert coverage['scored_oos_days'] == 0 and coverage['planned_slot_coverage'] is None
    assert coverage['predictions_without_complete_market_data'] == 0


def test_first_valid_checkpoint_wins_before_quotes_and_different_checkpoints_are_one_day(sources, tmp_path):
    assert run(sources, tmp_path)['status'] == 'paired_weather_prediction'
    first = next((tmp_path/'predictions').glob('*.json')).read_bytes()
    def forbidden(*args):
        pytest.fail('A duplicate must not request market data')
    assert run(sources, tmp_path, event_fetcher=forbidden)['status'] == 'duplicate_checkpoint_not_counted'
    assert next((tmp_path/'predictions').glob('*.json')).read_bytes() == first
    sources['now'] += timedelta(minutes=30)
    for row in sources['metars']:
        row['observed_at'] += timedelta(minutes=30)
    for book in sources['books']:
        book['timestamp'] = str(int(sources['now'].timestamp()*1000))
    assert run(sources, tmp_path)['status'] == 'paired_weather_prediction'
    summary = capture_coverage(tmp_path)
    assert summary['paired_predictions'] == 2 and summary['unique_eham_recorded_days'] == 1


@pytest.mark.parametrize('bad', ['missing_hour', 'duplicate_hour', 'future_issue', 'late_receipt',
                                'wrong_lead', 'wrong_station', 'future_metar', 'stale_metar',
                                'nan_temperature', 'invalid_hour_timestamp'])
def test_invalid_sources_are_attempts_not_forecasts(sources, tmp_path, bad):
    rows = sources['models']['gfs_global']
    if bad == 'missing_hour':
        rows.pop()
    elif bad == 'duplicate_hour':
        rows[-1] = deepcopy(rows[0])
    elif bad == 'future_issue':
        rows[0]['run_at'] = sources['now']+timedelta(seconds=1)
    elif bad == 'late_receipt':
        rows[0]['fetched_at'] = sources['now']+timedelta(seconds=1)
    elif bad == 'wrong_lead':
        rows[0]['run_at'] -= timedelta(hours=24)
    elif bad == 'wrong_station':
        sources['metars'][0]['raw'] = 'LEMD 021225Z CAVOK'
    elif bad == 'future_metar':
        sources['metars'][0]['observed_at'] = sources['now']+timedelta(seconds=1)
    elif bad == 'stale_metar':
        for row in sources['metars']:
            row['observed_at'] -= timedelta(hours=2)
    elif bad == 'nan_temperature':
        rows[0]['temp_c'] = float('nan')
    elif bad == 'invalid_hour_timestamp':
        rows[0]['valid_at'] = 'invalid'
    def no_price(*args):
        pytest.fail('Weather failure must not fetch markets')
    assert run(sources, tmp_path, event_fetcher=no_price)['status'] == 'blocked_attempt'
    assert len(list((tmp_path/'attempts').glob('*.json'))) == 1
    assert not (tmp_path/'predictions').exists()
    assert capture_coverage(tmp_path)['unique_eham_recorded_days'] == 0


def test_current_target_cannot_be_substituted_with_future_peak_history(sources, tmp_path):
    feed = {'contains_outcomes': False, 'generated_at': sources['now'].isoformat(),
            'peak_history': {'EHAM': [{'target_date': '2026-12-02', 'actual_first_peak_minute': 840}]}}
    result = run(sources, tmp_path, existing_feed=feed)
    assert 'noncausal_peak_history' in result['reasons']
    assert not (tmp_path/'predictions').exists()


@pytest.mark.parametrize('bad', ['missing_timestamp', 'future_timestamp', 'stale_timestamp',
                                'missing_size', 'crossed', 'no_fee', 'closed_market', 'wrong_event'])
def test_missing_market_provenance_never_becomes_confirmed_execution(sources, tmp_path, bad):
    book = sources['books'][0]
    if bad == 'missing_timestamp':
        book.pop('timestamp')
    elif bad == 'future_timestamp':
        book['timestamp'] = str(int((sources['now']+timedelta(seconds=1)).timestamp()*1000))
    elif bad == 'stale_timestamp':
        book['timestamp'] = str(int((sources['now']-timedelta(seconds=61)).timestamp()*1000))
    elif bad == 'missing_size':
        book['asks'][0].pop('size')
    elif bad == 'crossed':
        book['bids'][0]['price'] = '.5'
    elif bad == 'closed_market':
        sources['event']['markets'][0]['closed'] = True
    elif bad == 'wrong_event':
        sources['event']['slug'] = 'other-city-or-day'
    kwargs = {'fee_fetcher': lambda token: {}} if bad == 'no_fee' else {}
    result = run(sources, tmp_path, **kwargs)
    assert result['status'] == 'paired_weather_prediction'
    market = json.loads(next((tmp_path/'markets').glob('*.json')).read_text())
    assert market['net_pnl_usd'] is None and not market['fills_confirmed']
    assert capture_coverage(tmp_path)['predictions_without_complete_market_data'] == 1


def test_api_failure_leaves_prediction_and_missing_economics_visible(sources, tmp_path):
    def fail(*args):
        raise TimeoutError('No response')
    result = run(sources, tmp_path, event_fetcher=fail)
    assert result['status'] == 'paired_weather_prediction' and result['quotes'] == 0
    summary = capture_coverage(tmp_path)
    assert summary['paired_predictions'] == 1 and summary['predictions_without_complete_market_data'] == 1
    assert summary['release_recommendation'] == 'NO_RELEASE'


def test_quote_delay_is_not_hidden_by_nominal_forecast_time(sources, tmp_path):
    def delayed_event(config, target):
        sources['now'] += timedelta(seconds=121)
        for book in sources['books']:
            book['timestamp'] = str(int(sources['now'].timestamp()*1000))
        return sources['event']
    run(sources, tmp_path, event_fetcher=delayed_event)
    row = json.loads(next((tmp_path/'markets').glob('*.json')).read_text())
    assert all(not q['market_data_complete'] for q in row['quotes'])
    assert capture_coverage(tmp_path)['paired_predictions'] == 1


def test_one_dollar_quote_can_fail_minimum_order_size_without_becoming_a_fill(sources, tmp_path):
    sources['books'][0]['min_order_size'] = '5'
    run(sources, tmp_path)
    row = json.loads(next((tmp_path/'markets').glob('*.json')).read_text())
    analysis = row['quotes'][0]['book_analysis']
    assert analysis['one_dollar_depth_sufficient']
    assert not analysis['one_dollar_meets_minimum_size']
    assert analysis['net_pnl_usd'] is None and not analysis['fills_confirmed']


def test_tampered_archives_do_not_count_as_evidence(sources, tmp_path):
    run(sources, tmp_path)
    path = next((tmp_path/'predictions').glob('*.json'))
    row = json.loads(path.read_text())
    row['baseline']['forecast_center_c'] += 1
    path.write_text(json.dumps(row))
    summary = capture_coverage(tmp_path)
    assert summary['invalid_archives'] == 1 and summary['unique_eham_recorded_days'] == 0


def test_dst_hour_coverage_and_alignment_are_explicit(sources):
    assert len(expected_hours(date(2027, 3, 28))) == 23
    assert len(expected_hours(date(2027, 10, 31))) == 25
    model = sources['models']['gfs_global']
    observed = model[10]['valid_at']+timedelta(minutes=30)
    diag = aligned_temperature_diagnostic(sources['models'], observed,
                                          load_calibration_seed()['airports']['EHAM'])
    assert diag['raw_model_c']['gfs_global'] == pytest.approx((model[10]['temp_c']+model[11]['temp_c'])/2)
    assert not diag['used_by_candidate']
    assert CAPTURE_PROTOCOL['minimum_new_airport_days'] == 30


def test_changed_definition_cannot_collect_new_evidence(tmp_path, monkeypatch):
    from weatherman import opportunity_capture
    definition = verify_capture_definition()
    definition['frozen_files']['src/weatherman/opportunity_candidate.py'] = 'wrong-hash'
    path = tmp_path/'manifest.json'
    path.write_text(json.dumps(definition))
    monkeypatch.setattr(opportunity_capture, 'DEFINITION_MANIFEST', path)
    with pytest.raises(RuntimeError, match='definition changed'):
        capture_once(tmp_path/'records')
