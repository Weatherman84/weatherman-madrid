"""Scheduling adapter for the frozen EHAM recorder; never places orders.

Activation and each day's four planned slots are durable, separate records.
Only actual recordings qualify. A missed scheduler run cannot create a forecast.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

from .opportunity_capture import (
    CAPTURE_PROTOCOL_SHA256, _write_once, capture_coverage, capture_once, utc,
)
from .opportunity_feed import completed_peak_rows, load_peak_seed, merge_peak_history
from .opportunity_scanner import canonical_hash, checkpoint_schedule, expected_peak_time
from .providers import recent_metars

DATA_BRANCH = 'amsterdam-anchor-shadow-data'
PUBLIC_FEED = ('https://weatherman-opportunity-scanner-shadow.stefan-fleck.workers.dev/'
               'opportunity-scanner-feed.json')


def read_peak_feed():
    response = httpx.get(PUBLIC_FEED, timeout=15, headers={'User-Agent': 'Mozilla/5.0', 'Cache-Control': 'no-cache'})
    response.raise_for_status()
    return response.json()


def read_plan(path):
    value = json.loads(Path(path).read_text())
    expected = canonical_hash({k: v for k, v in value.items() if k != 'record_sha256'})
    if value.get('record_sha256') != expected:
        raise ValueError('Invalid immutable day-plan hash')
    return value


def activation_config(store):
    value = json.loads((Path(store)/'activation.json').read_text())
    if (value.get('enabled') is not True or value.get('airport') != 'EHAM'
            or value.get('automatic_collection') is not True
            or value.get('research_only') is not True or value.get('automatic_execution') is not False
            or value.get('automatic_promotion') is not False
            or value.get('capture_protocol_sha256') != CAPTURE_PROTOCOL_SHA256):
        raise ValueError('Unsafe or disabled research activation')
    utc(value['activated_at'])
    return value


def create_day_plan(store, now, feed, observations):
    target = now.astimezone(ZoneInfo('Europe/Amsterdam')).date()
    if (feed.get('contains_outcomes') is not False or feed.get('research_only') is not True
            or utc(feed['generated_at']) > now):
        raise ValueError('Unsafe peak feed')
    history = feed.get('peak_history', {}).get('EHAM', [])
    if any(str(r['target_date']) >= target.isoformat() for r in history):
        raise ValueError('Current/future outcomes in peak history')
    if not observations or any(utc(r['observed_at']) > now for r in observations):
        raise ValueError('Unavailable or future METAR source for day plan')
    peaks = merge_peak_history(load_peak_seed()['airports']['EHAM'], history,
            completed_peak_rows(observations, zone_name='Europe/Amsterdam', before=target))
    peak = expected_peak_time(peaks, target, 'Europe/Amsterdam')
    slots = checkpoint_schedule(peak.get('expected_peak_local'))
    if len(slots) != 4:
        raise ValueError('Four planned checkpoints required')
    payload = {'schema_version': 'eham_capture_day_plan_v1', 'created_at': now.isoformat(),
               'target_date': target.isoformat(), 'airport': 'EHAM', 'slots': slots,
               'capture_protocol_sha256': CAPTURE_PROTOCOL_SHA256,
               'peak_feed': {'generated_at': now.isoformat(), 'contains_outcomes': False,
                             'research_only': True, 'peak_history': {'EHAM': peaks}},
               'source_peak_feed': feed, 'source_metars': observations,
               'created_before_first_window': now <= utc(slots[0]['checkpoint_utc'])-timedelta(minutes=15),
               'research_only': True, 'automatic_promotion': False, 'automatic_execution': False}
    path = Path(store)/'plans'/(target.isoformat()+'.json')
    return _write_once(path, payload)


def qualifying_prediction_rows(store, plan):
    output = []
    for path in (Path(store)/'predictions').glob('*.json'):
        row = json.loads(path.read_text())
        if row.get('target_date') != plan['target_date']:
            continue
        digest = row.pop('record_sha256')
        if canonical_hash(row) != digest:
            continue
        for slot in plan['slots']:
            scheduled = utc(slot['checkpoint_utc'])
            # Compare actual recording time as well as weather cutoff, never just
            # a successful workflow or a nominal trigger timestamp.
            if (row.get('status') == 'paired_weather_prediction' and not row.get('quality_reasons')
                    and row.get('capture_protocol_sha256') == CAPTURE_PROTOCOL_SHA256
                    and row['baseline']['checkpoint'] == slot['checkpoint']
                    and abs((utc(row['prediction_recorded_at'])-scheduled).total_seconds()) <= 900
                    and utc(row['prediction_recorded_at']) >= utc(plan['created_at'])):
                output.append({'checkpoint': slot['checkpoint'], 'prediction_sha256': digest})
    return output


def write_status(store, now, activation, result):
    rows = []
    all_dates = set()
    today = now.astimezone(ZoneInfo('Europe/Amsterdam')).date()
    first = datetime.fromisoformat(activation['first_target_date']).date()
    for path in sorted((Path(store)/'plans').glob('*.json')):
        plan = read_plan(path)
        if plan['target_date'] < first.isoformat() or plan['target_date'] > today.isoformat():
            continue
        all_dates.add(plan['target_date'])
        pairs = {r['checkpoint']: r for r in qualifying_prediction_rows(store, plan)}
        for slot in plan['slots']:
            closed = now > utc(slot['checkpoint_utc'])+timedelta(minutes=15)
            rows.append({'target_date': plan['target_date'], **slot,
                         'status': 'recorded' if slot['checkpoint'] in pairs else 'missed' if closed else 'pending',
                         'prediction_sha256': pairs.get(slot['checkpoint'], {}).get('prediction_sha256')})
    missing_days = []
    day = first
    while day < today:
        if day.isoformat() not in all_dates:
            missing_days.append(day.isoformat())
        day += timedelta(days=1)
    inventory = capture_coverage(store)
    status = {'schema_version': 'eham_capture_operations_v1', 'generated_at': now.isoformat(),
              'activation': activation, 'last_operation': result, 'planned_slots': rows,
              'missing_plan_days': missing_days,
              'missing_plan_expected_slots': 4*len(missing_days),
              'recorded_slots': sum(r['status'] == 'recorded' for r in rows),
              'missed_slots': sum(r['status'] == 'missed' for r in rows),
              'pending_slots': sum(r['status'] == 'pending' for r in rows),
              'distinct_qualifying_eham_days': len({r['target_date'] for r in rows if r['status'] == 'recorded'}),
              'inventory': inventory, 'status': 'ARMED' if today < first else 'ACTIVE_RESEARCH_COLLECTION',
              'research_only': True, 'automatic_promotion': False, 'automatic_execution': False,
              'scored_oos_days': 0, 'model_release': False, 'trades': 0,
              'operations_code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    # Only the derived status is replaceable; activation, plans and raw records
    # remain append-only and are checked by the workflow before committing.
    (Path(store)/'journal.json').write_text(json.dumps(status, sort_keys=True, indent=2)+'\n')
    return status


def run_collection(store, *, clock=lambda: datetime.now(timezone.utc),
                   feed_loader=read_peak_feed, metar_fetcher=recent_metars, capture=capture_once):
    store = Path(store)
    now = utc(clock())
    activation = activation_config(store)
    today = now.astimezone(ZoneInfo('Europe/Amsterdam')).date().isoformat()
    result = {'status': 'armed_before_first_target', 'trades': 0}
    if now < utc(activation['activated_at']):
        raise ValueError('Clock before activation; no backdating')
    if today >= activation['first_target_date']:
        path = store/'plans'/(today+'.json')
        try:
            if path.exists():
                plan = read_plan(path)
            else:
                feed = feed_loader()
                observations = metar_fetcher('EHAM', hours=48)
                plan = create_day_plan(store, utc(clock()), feed, observations)
            due = [s for s in plan['slots'] if abs((utc(clock())-utc(s['checkpoint_utc'])).total_seconds()) <= 900]
            recorded = {r['checkpoint'] for r in qualifying_prediction_rows(store, plan)}
            due = [s for s in due if s['checkpoint'] not in recorded]
            if due:
                result = capture(store, clock=clock, existing_feed=plan['peak_feed'])
            else:
                result = {'status': 'no_unrecorded_slot_in_window', 'trades': 0}
        except Exception as exc:
            result = {'status': 'collection_error', 'error': type(exc).__name__, 'trades': 0}
    _write_once(store/'operations'/(now.strftime('%Y%m%dT%H%M%S%f')+'-'+uuid4().hex+'.json'),
                {'checked_at': now.isoformat(), **result, 'research_only': True,
                 'automatic_promotion': False, 'automatic_execution': False})
    return write_status(store, utc(clock()), activation, result)
