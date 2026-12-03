"""Prospective source v3: model maximum and curve from the SAME hourly payload.

Provider daily extrema remain raw diagnostics. This is a new evidence cohort,
not relaxed matching of v1/v2 daily products and not historical reprocessing.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json

import httpx

from .madrid_coherent_inputs import (
    FORECAST_URL, METADATA_MODELS, parse_model as parse_v2, request_params,
)
from .madrid_late_shadow_model import MODELS, cutoff, digest, instant
from .shadow_capture_health import CaptureRejected

SOURCE_CLASS = 'live_open_meteo_hourly_max_day_v3'
SOURCE_CONTRACT = {
    'source_class': SOURCE_CLASS, 'request': request_params('TARGET_DATE'),
    'first_target_date': '2026-12-04',
    'models': list(MODELS), 'maximum_definition': 'maximum_of_complete_local_day_hourly_temperature_2m',
    'provider_daily_maximum': 'archived_diagnostic_only_not_a_predictor',
    'coverage': 'all hourly UTC instants of Europe/Madrid target day including DST',
    'metadata': 'stable around payload AND revalidated before the decision',
    'maximum_run_age_hours': 48, 'no_older_run_substitution': True,
    'receipt': 'payload and revalidation before capture and 16:00 cutoff',
    'legacy_input_cohorts': 'preserved_separate_not_replayed',
}
CONTRACT_SHA = digest(SOURCE_CONTRACT)


def parse_model(day, model, payload, before, after, fetched_at):
    if str(day) < SOURCE_CONTRACT['first_target_date']:
        raise CaptureRejected('before_source_activation', 'Hourly-max v3 is not historical OOS evidence', model=model)
    # Validate the original full local-day shape/times/metadata before deriving
    # anything. V2 parsing itself does not assert daily/hourly equality.
    forecast, hourly = parse_v2(day, model, payload, before, after, fetched_at)
    provider_max = forecast['max_temp_c']
    forecast.update(max_temp_c=max(p['temp_c'] for p in hourly),
                    max_temp_definition=SOURCE_CONTRACT['maximum_definition'],
                    provider_daily_max_c=provider_max,
                    provenance_status='complete hourly-day maximum; stable current-product metadata')
    return forecast, hourly


def _failure(exc, model):
    if isinstance(exc, CaptureRejected):
        return exc
    details = {'model': model, 'error_class': type(exc).__name__}
    if isinstance(exc, httpx.HTTPStatusError):
        details['http_status'] = exc.response.status_code
    return CaptureRejected('model_source_unavailable', 'Current model source unavailable', **details)


def fetch_models(day, *, clock=lambda: datetime.now(timezone.utc), client_factory=httpx.Client):
    def fetch(model):
        if instant(clock()) >= cutoff(day)-timedelta(seconds=90):
            raise CaptureRejected('insufficient_capture_time', 'Less than 90 seconds remain for capture', model=model)
        url = f'https://api.open-meteo.com/data/{METADATA_MODELS[model]}/static/meta.json'
        params = {**request_params(day), 'models': model}
        try:
            with client_factory(timeout=8, follow_redirects=True) as client:
                def get(url, params=None):
                    r = client.get(url, params=params)
                    r.raise_for_status()
                    if len(r.content) > 1_000_000:
                        raise CaptureRejected('oversized_source', 'Oversized source', model=model)
                    return r
                before, weather = get(url), get(FORECAST_URL, params)
                after = get(url)
                received = instant(clock())
            f, h = parse_model(day, model, weather.json(), before.json(), after.json(), received)
            return f, h, {'model': model, 'request': params, 'received_at': received.isoformat(),
                          'raw_forecast_text': weather.text, 'metadata_before_text': before.text,
                          'metadata_after_text': after.text}
        except (httpx.HTTPError, ValueError) as exc:
            raise _failure(exc, model) from None
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(fetch, MODELS))
    return {'forecasts': [r[0] for r in results], 'hourly': [p for r in results for p in r[1]],
            'archive': {'source_class': SOURCE_CLASS, 'target_date': str(day),
                        'source_contract_sha256': CONTRACT_SHA,
                        'classification': 'prospective_input_bundle_not_forecast',
                        'models': [r[2] for r in results]}}


def revalidate_models(bundle, *, clock=lambda: datetime.now(timezone.utc), client_factory=httpx.Client):
    """Reject changed latest cycles; callers may refetch, never use an older run."""
    def check(raw):
        model = raw['model']
        try:
            with client_factory(timeout=5, follow_redirects=True) as client:
                response = client.get(f'https://api.open-meteo.com/data/{METADATA_MODELS[model]}/static/meta.json')
                response.raise_for_status()
                if len(response.content) > 1_000_000:
                    raise CaptureRejected('oversized_source', 'Oversized metadata', model=model)
            checked = instant(clock())
            validate_revalidation(bundle['archive']['target_date'], raw, response.text, checked)
            return {**raw, 'revalidated_metadata_text': response.text, 'revalidated_at': checked.isoformat()}
        except (httpx.HTTPError, ValueError) as exc:
            raise _failure(exc, model) from None
    with ThreadPoolExecutor(max_workers=3) as pool:
        updated = list(pool.map(check, bundle['archive']['models']))
    return {**bundle, 'archive': {**bundle['archive'], 'models': updated}}


def validate_revalidation(day, raw, text, checked_at):
    old, current = json.loads(raw['metadata_after_text']), json.loads(text)
    at = instant(checked_at)
    if not instant(raw['received_at']) <= at < cutoff(day):
        raise CaptureRejected('outside_window', 'Metadata revalidation outside causal receipt order', model=raw['model'])
    if any(current.get(k) != old.get(k) for k in ('last_run_initialisation_time', 'last_run_availability_time')):
        raise CaptureRejected('model_updated_before_capture', 'Latest run changed after preparation', model=raw['model'])


def validate_bundle(row):
    bundle = row.get('coherent_input_bundle', {})
    if (bundle.get('source_class') != SOURCE_CLASS or bundle.get('target_date') != row['target_date']
            or bundle.get('source_contract_sha256') != CONTRACT_SHA
            or len(bundle.get('models', [])) != len(MODELS)
            or {r['model'] for r in bundle['models']} != set(MODELS)):
        raise ValueError('Invalid hourly-max source contract')
    snapshots = row['source_snapshot']
    captured = instant(row['captured_at'])
    for raw in bundle['models']:
        model = raw['model']
        if raw['request'] != {**request_params(row['target_date']), 'models': model}:
            raise ValueError('Changed hourly source request')
        forecast, hourly = parse_model(row['target_date'], model, json.loads(raw['raw_forecast_text']),
                json.loads(raw['metadata_before_text']), json.loads(raw['metadata_after_text']), raw['received_at'])
        validate_revalidation(row['target_date'], raw, raw['revalidated_metadata_text'], raw['revalidated_at'])
        if not instant(raw['revalidated_at']) <= captured:
            raise ValueError('Revalidation after decision capture')
        if (forecast not in snapshots['forecasts']
                or hourly != [p for p in snapshots['hourly'] if p['model'] == model]
                or row['models'][model] != forecast['max_temp_c']):
            raise ValueError('Hourly source does not reproduce frozen inputs')
    from .madrid_late_shadow_inputs import build_input
    rebuilt = build_input(row['target_date'], captured, **snapshots)
    for key in ('models', 'features', 'curve_available'):
        if row[key] != rebuilt[key]:
            raise ValueError('Frozen hourly features do not reproduce the source snapshot')
    if row['curve_audit']['models'] != rebuilt['curve_audit']['models']:
        raise ValueError('Curve audit does not reproduce hourly model paths')
    return bundle


def probe_sources(day, *, clock=lambda: datetime.now(timezone.utc), client_factory=httpx.Client):
    """Current provider health ONLY; no pre-cutoff forecast or database access."""
    from .madrid_late_shadow_model import bounds
    start, end = bounds(day)
    expected = [int((start+timedelta(hours=i)).timestamp())
                for i in range(int((end-start).total_seconds()/3600))]
    def probe(model):
        try:
            with client_factory(timeout=8, follow_redirects=True) as client:
                url = f'https://api.open-meteo.com/data/{METADATA_MODELS[model]}/static/meta.json'
                meta = client.get(url)
                meta.raise_for_status()
                response = client.get(FORECAST_URL, params={**request_params(day), 'models': model})
                response.raise_for_status()
                if max(len(response.content), len(meta.content)) > 1_000_000:
                    raise ValueError('Oversized audit response')
                payload, metadata = response.json(), meta.json()
            at = instant(clock())
            run, available = (metadata.get(k) for k in ('last_run_initialisation_time', 'last_run_availability_time'))
            if (not isinstance(run, (float, int)) or not isinstance(available, (float, int))
                    or not run <= available <= at.timestamp()
                    or at.timestamp()-run > 48*3600):
                raise ValueError('Missing, stale or future provider metadata')
            hourly = payload.get('hourly', {})
            temps = hourly.get('temperature_2m', [])
            if (hourly.get('time') != expected or len(temps) != len(expected)
                    or any(not isinstance(v, (int, float)) for v in temps)):
                raise ValueError('Incomplete audit curve')
            import math
            if not all(math.isfinite(v) for v in temps):
                raise ValueError('Nonfinite audit curve')
            maximum = max(temps)
            daily = payload.get('daily', {}).get('temperature_2m_max', [None])[0]
            return {'model': model, 'status': 'complete_hourly_day', 'hours': len(temps),
                    'provider_daily_max_c': daily, 'hourly_max_c': maximum,
                    'provider_daily_minus_hourly_c': daily-maximum if isinstance(daily, (int, float)) else None,
                    'metadata_run': metadata.get('last_run_initialisation_time'),
                    'diagnostic_at': instant(clock()).isoformat()}
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
            return {'model': model, 'status': 'unavailable', 'error_class': type(exc).__name__}
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(probe, MODELS))
    return {'source_class': SOURCE_CLASS, 'target_date': str(day), 'generated_at': instant(clock()).isoformat(),
            'classification': 'provider_health_diagnostic_not_forecast_not_oos', 'models': results,
            'healthy_models': sum(r['status'] == 'complete_hourly_day' for r in results),
            'production_database_queries': 0, 'research_only': True,
            'automatic_promotion': False, 'automatic_execution': False}
