"""Manual EHAM research capture. No scheduler, selector, order or database writes.

Weather predictions are sealed on disk before requesting market information.
Provider and local receipt times are separate; missing timestamps never receive
a fabricated fallback. The active scanner and the frozen candidate are untouched.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from . import opportunity_candidate, opportunity_feed, opportunity_scanner
from .opportunity_candidate import PROTOCOL_SHA256, counterfactual_forecast
from .opportunity_feed import (
    build_forecast_snapshot, completed_peak_rows, load_calibration_seed,
    load_peak_seed, merge_peak_history, previous_run_hourly_d1,
)
from .opportunity_scanner import canonical_hash, load_airport_config
from .providers import (
    POLYMARKET_CLOB_URL, POLYMARKET_GAMMA_URL, _get, _json_array, _post,
    _temperature_range, polymarket_event_slug, recent_metars,
)

CAPTURE_PROTOCOL = {
    'version': 'eham_paired_capture_v1', 'airport': 'EHAM',
    'earliest_target_date': '2026-12-02', 'candidate_protocol_sha256': PROTOCOL_SHA256,
    'research_only': True, 'automatic_execution': False, 'automatic_promotion': False,
    'prediction_scope': 'all_quality_eligible_checkpoints_without_high_interest_reselection',
    'control': 'frozen_producer_recomputed_on_identical_archived_weather_inputs',
    'active_scanner_journal_identity': 'not_claimed; independent paired research control',
    'minimum_new_airport_days': 30, 'maximum_collection_seconds': 900,
    'checkpoint_tolerance_minutes': 15, 'metar_maximum_age_minutes': 90,
    'quote_maximum_age_seconds': 60, 'prediction_to_quote_maximum_seconds': 120,
    'model_hours': 'complete local target day; original fixed per-valid-hour 24h lead',
    'time_alignment': 'diagnostic only; v1 candidate retains frozen legacy timing',
    'repeated_checkpoint': 'first weather-valid recording wins before any quote is requested',
    'failures': 'append-only attempts; never forecasts or scored OOS days',
    'economic_evidence': 'all available buckets, raw depth, per-token fee response; no assumed fills',
    'fees': 'raw rate response is not a verified complete fee formula or realized net P&L',
    'release': 'manual assessment only; no automatic release at day 30',
}
CAPTURE_PROTOCOL_SHA256 = canonical_hash(CAPTURE_PROTOCOL)
DEFINITION_MANIFEST = Path(__file__).resolve().parents[2]/'research/scanner_amsterdam_capture_v1/MANIFEST.json'


def verify_capture_definition():
    definition = json.loads(DEFINITION_MANIFEST.read_text())
    root = Path(__file__).resolve().parents[2]
    if definition['capture_protocol_sha256'] != CAPTURE_PROTOCOL_SHA256:
        raise RuntimeError('Capture protocol changed; a new frozen definition is required')
    for path, digest in definition['frozen_files'].items():
        if hashlib.sha256((root/path).read_bytes()).hexdigest() != digest:
            raise RuntimeError('Capture definition changed: '+path)
    return definition


def utc(value):
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Timezone is required')
    return parsed.astimezone(timezone.utc)


def _jsonable(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _write_once(path, payload):
    payload = _jsonable(payload)
    payload['record_sha256'] = canonical_hash(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(payload, stream, sort_keys=True, allow_nan=False)
        stream.write('\n')
    return payload


def _receive(fetch, clock, *args, **kwargs):
    requested = utc(clock())
    try:
        data, error = _jsonable(fetch(*args, **kwargs)), None
    except Exception as exc:
        data, error = None, type(exc).__name__
    received = utc(clock())
    if received < requested:
        raise ValueError('Clock moved backwards')
    return {'requested_at': requested.isoformat(), 'received_at': received.isoformat(),
            'data': data, 'error': error}


def expected_hours(target):
    zone = ZoneInfo('Europe/Amsterdam')
    first = datetime.combine(target, time.min, tzinfo=zone).astimezone(timezone.utc)
    end = datetime.combine(target+timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc)
    return [first+timedelta(hours=i) for i in range(int((end-first).total_seconds()/3600))]


def validate_weather(models, observations, target, cutoff):
    required = set(expected_hours(target))
    errors = []
    for model in load_airport_config()['common_models']:
        rows = models.get(model, [])
        try:
            if len(rows) != len(required) or {utc(r['valid_at']) for r in rows} != required:
                raise ValueError('Incomplete or duplicate hours')
            for row in rows:
                valid, issued, fetched = (utc(row[k]) for k in ('valid_at', 'run_at', 'fetched_at'))
                if (row['model'] != model or valid-issued != timedelta(hours=24)
                        or issued > cutoff or not issued <= fetched <= cutoff
                        or not math.isfinite(float(row['temp_c']))):
                    raise ValueError('Invalid source time or temperature')
        except (ValueError, KeyError, TypeError):
            errors.append('incomplete_or_noncausal_curve:'+model)
    try:
        if not observations:
            raise ValueError('No METAR')
        for row in observations:
            if (utc(row['observed_at']) > cutoff or not math.isfinite(float(row['temp_c']))
                    or not re.match(r'^(?:(?:METAR|SPECI)\s+)?EHAM\s', str(row.get('raw', '')))):
                raise ValueError('Invalid METAR station, value or time')
        latest = max(utc(row['observed_at']) for row in observations)
        if not 0 <= (cutoff-latest).total_seconds() <= 90*60:
            raise ValueError('Stale METAR')
    except (ValueError, KeyError, TypeError):
        errors.append('missing_stale_or_noncausal_eham_metar')
    return errors


def aligned_temperature_diagnostic(models, observed_at, calibration):
    """Linear interpolation at METAR time; diagnostic, never a new forecast."""
    at = utc(observed_at)
    raw = {}
    for model, rows in models.items():
        left = max((r for r in rows if utc(r['valid_at']) <= at),
                   key=lambda r: utc(r['valid_at']), default=None)
        right = min((r for r in rows if utc(r['valid_at']) >= at),
                    key=lambda r: utc(r['valid_at']), default=None)
        if left is None or right is None:
            return {'available': False, 'reason': 'metar_time_not_bracketed'}
        seconds = (utc(right['valid_at'])-utc(left['valid_at'])).total_seconds()
        weight = (at-utc(left['valid_at'])).total_seconds()/seconds if seconds else 0.
        raw[model] = float(left['temp_c'])+weight*(float(right['temp_c'])-float(left['temp_c']))
    return {'available': True, 'observed_at': at.isoformat(), 'raw_model_c': raw,
            'bias_corrected_model_c': {m: v-float(calibration['bias_c'][m]) for m, v in raw.items()},
            'used_by_candidate': False}


def read_event(config, target):
    return _get(f'{POLYMARKET_GAMMA_URL}/events/slug/{polymarket_event_slug(config, target)}',
                attempts=2, timeout=15)


def read_books(tokens):
    # POST /books is the documented public batch READ endpoint, never POST /order.
    return _post(f'{POLYMARKET_CLOB_URL}/books', [{'token_id': t} for t in tokens], timeout=10)


def read_fee(token):
    return _get(f'{POLYMARKET_CLOB_URL}/fee-rate', {'token_id': token}, attempts=2, timeout=10)


def _markets(event, expected_slug):
    if not isinstance(event, dict) or event.get('slug') != expected_slug:
        raise ValueError('Wrong event/date')
    description = str(event.get('description') or '')
    result = []
    for market in event.get('markets', []):
        outcomes, tokens = (_json_array(market.get(k)) for k in ('outcomes', 'clobTokenIds'))
        try:
            token = str(tokens[[str(v).casefold() for v in outcomes].index('yes')])
            low, high = _temperature_range(str(market.get('groupItemTitle') or market.get('question') or ''))
            if low is None and high is None:
                continue
            if any(v is not None and (not math.isfinite(float(v)) or not float(v).is_integer()) for v in (low, high)):
                continue
            result.append({'market_id': str(market['id']), 'token_id': token,
                           'bucket_low_c': low, 'bucket_high_c': high,
                           'open': market.get('closed') is False and market.get('active') is True
                                   and market.get('acceptingOrders') is True,
                           'fees_enabled': market.get('feesEnabled'),
                           'description_sha256': hashlib.sha256(str(market.get('description') or description).encode()).hexdigest(),
                           'station_eham_mentioned': 'EHAM' in str(market.get('description') or description).upper()})
        except (ValueError, KeyError, IndexError, TypeError):
            continue
    if not result or len({m['token_id'] for m in result}) != len(result):
        raise ValueError('No valid unique market tokens')
    return result


def _book_analysis(book, received, prediction_at):
    try:
        timestamp = float(book['timestamp'])
        at = datetime.fromtimestamp(timestamp/1000 if timestamp > 10_000_000_000 else timestamp, timezone.utc)
        if not 0 <= (received-at).total_seconds() <= CAPTURE_PROTOCOL['quote_maximum_age_seconds']:
            raise ValueError('Stale or future book')
        if not 0 <= (received-prediction_at).total_seconds() <= CAPTURE_PROTOCOL['prediction_to_quote_maximum_seconds']:
            raise ValueError('Late receipt')
        def levels(side):
            output = [(float(r['price']), float(r['size'])) for r in book[side]]
            if any(not (math.isfinite(p) and math.isfinite(s) and 0 < p < 1 and s > 0) for p, s in output):
                raise ValueError('Invalid depth')
            return sorted(output)
        asks, bids = levels('asks'), levels('bids')
        if not asks or not bids or bids[-1][0] > asks[0][0]:
            raise ValueError('Empty or crossed book')
        min_size = float(book['min_order_size'])
        if not math.isfinite(min_size) or min_size <= 0:
            raise ValueError('Unknown minimum order size')
        remaining, shares = 1., 0.
        for price, size in asks:
            spend = min(remaining, price*size)
            shares += spend/price
            remaining -= spend
        return {'quality': 'archived_depth_only', 'book_timestamp': at.isoformat(),
                'best_bid': bids[-1][0], 'best_ask': asks[0][0],
                'available_ask_notional_usd': sum(p*s for p, s in asks),
                'one_dollar_depth_sufficient': remaining < 1e-9,
                'one_dollar_shares_before_fees': shares if remaining < 1e-9 else None,
                'one_dollar_meets_minimum_size': remaining < 1e-9 and shares >= min_size,
                'fills_confirmed': False, 'net_pnl_usd': None}
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        return {'quality': 'blocked_missing_stale_or_invalid_book', 'fills_confirmed': False, 'net_pnl_usd': None}


def capture_once(store, *, clock=lambda: datetime.now(timezone.utc),
                 forecast_fetcher=previous_run_hourly_d1, metar_fetcher=recent_metars,
                 event_fetcher=read_event, book_fetcher=read_books, fee_fetcher=read_fee,
                 existing_feed=None):
    """One unscheduled attempt. CLI never accepts an as-of or historical date."""
    definition = verify_capture_definition()
    store = Path(store)
    started = utc(clock())
    config = load_airport_config()['airports']['EHAM']
    zone = ZoneInfo(config['timezone'])
    target = started.astimezone(zone).date()
    attempt_id = started.strftime('%Y%m%dT%H%M%S%f')+'-'+uuid4().hex
    sources, models = {}, {}
    for model in load_airport_config()['common_models']:
        receipt = _receive(forecast_fetcher, clock, config, model, target)
        sources[model] = receipt
        try:
            models[model] = [r for r in (receipt['data'] or [])
                             if utc(r['valid_at']).astimezone(zone).date() == target]
        except (ValueError, KeyError, TypeError):
            models[model] = []  # Raw invalid response stays in the attempt archive.
    sources['metar'] = _receive(metar_fetcher, clock, 'EHAM', hours=48)
    observations = sources['metar']['data'] or []
    cutoff = utc(clock())
    reasons = validate_weather(models, observations, target, cutoff)
    if target.isoformat() < CAPTURE_PROTOCOL['earliest_target_date']:
        reasons.append('before_frozen_capture_start')
    if not 0 <= (cutoff-started).total_seconds() <= CAPTURE_PROTOCOL['maximum_collection_seconds']:
        reasons.append('collection_too_slow_or_day_changed')
    if cutoff.astimezone(zone).date() != target:
        reasons.append('target_day_changed')
    previous_history = []
    if existing_feed is not None:
        try:
            if (existing_feed.get('contains_outcomes') is not False
                    or utc(existing_feed['generated_at']) > cutoff):
                reasons.append('unsafe_peak_history_source')
            else:
                previous_history = existing_feed.get('peak_history', {}).get('EHAM', [])
                if any(str(r['target_date']) >= target.isoformat() for r in previous_history):
                    reasons.append('noncausal_peak_history')
        except (ValueError, KeyError, TypeError):
            reasons.append('unsafe_peak_history_source')
    peaks = merge_peak_history(load_peak_seed()['airports']['EHAM'], previous_history,
                              completed_peak_rows(observations, zone_name=config['timezone'], before=target)) if not reasons else []
    base = {'schema_version': 'eham_paired_capture_v1', 'attempt_id': attempt_id,
            'started_at': started.isoformat(), 'weather_cutoff_at': cutoff.isoformat(),
            'airport': 'EHAM', 'target_date': target.isoformat(),
            'capture_protocol_sha256': CAPTURE_PROTOCOL_SHA256, 'candidate_protocol_sha256': PROTOCOL_SHA256,
            'definition_manifest_sha256': canonical_hash(definition),
            'research_only': True, 'automatic_promotion': False, 'automatic_execution': False,
            'sources': sources, 'production_database_queries': 0, 'trades': 0,
            'implementation_sha256': {Path(m.__file__).name: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
                                      for m in (opportunity_candidate, opportunity_feed, opportunity_scanner)},
            'capture_code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    if not reasons:
        baseline = build_forecast_snapshot(airport='EHAM', airport_config=config, target=target,
                    as_of=cutoff, model_rows=models, observations=observations,
                    calibration=load_calibration_seed()['airports']['EHAM'], peak_history=peaks)
        candidate = counterfactual_forecast(baseline)
        reasons.extend(baseline['data_quality_warnings'])
        if candidate['status'] != 'counterfactual_only':
            reasons.append(candidate.get('reason', 'candidate_unavailable'))
        base.update(baseline=baseline, candidate=candidate, peak_history=peaks,
                    baseline_input_sha256=canonical_hash(_jsonable(baseline)),
                    weather_sources_sha256=canonical_hash(sources),
                    alignment_diagnostic=aligned_temperature_diagnostic(models, baseline['weather_observed_at'],
                                               load_calibration_seed()['airports']['EHAM']))
    base['quality_reasons'] = sorted(set(reasons))
    base['status'] = 'blocked_attempt' if reasons else 'paired_weather_prediction'
    sealed_at = utc(clock())
    base['prediction_recorded_at'] = sealed_at.isoformat()
    # Attempts include source failures; a zero-count or missing attempt is never an OOS forecast.
    if reasons:
        _write_once(store/'attempts'/f'{attempt_id}.json', base)
        return {'status': 'blocked_attempt', 'reasons': base['quality_reasons'], 'trades': 0}
    identity = {'target_date': target.isoformat(), 'airport': 'EHAM',
                'checkpoint': base['baseline']['checkpoint'], 'capture_protocol_sha256': CAPTURE_PROTOCOL_SHA256}
    prediction_path = store/'predictions'/(canonical_hash(identity)+'.json')
    try:
        prediction = _write_once(prediction_path, base)
    except FileExistsError:
        _write_once(store/'attempts'/f'{attempt_id}.json', {**base, 'status': 'duplicate_checkpoint_not_counted'})
        return {'status': 'duplicate_checkpoint_not_counted', 'trades': 0}
    _write_once(store/'attempts'/f'{attempt_id}.json', {'status': 'paired_weather_prediction',
                'prediction_sha256': prediction['record_sha256'], **identity})
    # All market requests happen AFTER the immutable weather pair is written.
    event = _receive(event_fetcher, clock, config, target)
    try:
        markets = _markets(event['data'], polymarket_event_slug(config, target))
    except (ValueError, TypeError):
        markets = []
    # Fees are received first so they cannot silently arrive after the quoted
    # decision point. A slow fee request will make the later book too late for
    # this frozen weather prediction rather than backdating the price.
    fee_receipts = {m['token_id']: _receive(fee_fetcher, clock, m['token_id']) for m in markets}
    books = _receive(book_fetcher, clock, [m['token_id'] for m in markets]) if markets else None
    received = utc(books['received_at']) if books else None
    raw_books = books['data'] if books and isinstance(books['data'], list) else []
    by_token = {str(b.get('asset_id', '')): b for b in raw_books if isinstance(b, dict)}
    quotes = []
    for market in markets:
        token = market['token_id']
        fee = fee_receipts[token]
        analysis = _book_analysis(by_token.get(token), received, sealed_at)
        quality = []
        if not market['open']:
            quality.append('market_not_confirmed_open')
        if not market['station_eham_mentioned']:
            quality.append('settlement_station_not_confirmed')
        if analysis['quality'] != 'archived_depth_only':
            quality.append(analysis['quality'])
        if not isinstance(market['fees_enabled'], bool):
            quality.append('fees_enabled_unknown')
        try:
            base_fee = float(fee['data']['base_fee'])
            if not math.isfinite(base_fee) or base_fee < 0:
                raise ValueError('Invalid fee response')
        except (ValueError, KeyError, TypeError):
            quality.append('fee_rate_unknown')
        quote = {**market, 'book': by_token.get(token), 'fee_receipt': fee,
                 'book_analysis': analysis, 'quality_reasons': quality,
                 'market_data_complete': not quality,
                 'execution_confirmed': False}
        quotes.append(quote)
    economic = {'prediction_sha256': prediction['record_sha256'], 'event_receipt': event,
                'book_receipt': books, 'quotes': quotes, 'recorded_at': utc(clock()).isoformat(),
                'status': 'research_market_capture_execution_unconfirmed', 'trades': 0,
                'research_only': True, 'automatic_promotion': False, 'automatic_execution': False,
                'settlement_semantics_verified': False, 'verified_fee_formula': False,
                'fills_confirmed': False, 'net_pnl_usd': None}
    _write_once(store/'markets'/f'{attempt_id}.json', economic)
    return {'status': 'paired_weather_prediction', 'quotes': len(quotes),
            'prediction_sha256': prediction['record_sha256'], 'trades': 0,
            'release_recommendation': 'NO_RELEASE'}


def capture_coverage(store):
    """Count valid sealed records, never infer scoring or unobserved slots."""
    definition_sha = canonical_hash(verify_capture_definition())
    records, invalid = [], 0
    markets = {}
    for path in (Path(store)/'markets').glob('*.json'):
        try:
            row = json.loads(path.read_text())
            digest = row.pop('record_sha256')
            if canonical_hash(row) != digest:
                raise ValueError('Invalid hash')
            markets[row['prediction_sha256']] = row
        except (ValueError, KeyError, TypeError):
            invalid += 1
    for path in (Path(store)/'predictions').glob('*.json'):
        try:
            row = json.loads(path.read_text())
            digest = row.pop('record_sha256')
            if (canonical_hash(row) != digest or row['status'] != 'paired_weather_prediction'
                    or row['capture_protocol_sha256'] != CAPTURE_PROTOCOL_SHA256
                    or row['candidate_protocol_sha256'] != PROTOCOL_SHA256
                    or row['definition_manifest_sha256'] != definition_sha
                    or row['airport'] != 'EHAM' or row['quality_reasons']
                    or row['target_date'] < CAPTURE_PROTOCOL['earliest_target_date']):
                raise ValueError('Invalid prediction')
            row['record_sha256'] = digest
            records.append(row)
        except (ValueError, KeyError, TypeError):
            invalid += 1
    days = sorted({r['target_date'] for r in records})
    return {'paired_predictions': len(records), 'unique_eham_recorded_days': len(days),
            'recorded_dates': days,
            'predictions_without_market_archive': sum(r['record_sha256'] not in markets for r in records),
            'predictions_without_complete_market_data': sum(
                not markets.get(r['record_sha256'], {}).get('quotes')
                or not all(q.get('market_data_complete') for q in markets[r['record_sha256']]['quotes'])
                for r in records),
            'invalid_archives': invalid,
            'scored_oos_days': 0, 'planned_slot_coverage': None,
            'interpretation': 'recorded weather pairs only; outcomes and activation slot plan not supplied',
            'minimum_days_alone_is_release': False, 'release_recommendation': 'NO_RELEASE',
            'research_only': True, 'automatic_promotion': False, 'automatic_execution': False}
