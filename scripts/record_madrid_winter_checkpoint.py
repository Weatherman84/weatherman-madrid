"""Capture the additional winter checkpoint with verified read-only production access."""

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re

from sqlalchemy import create_engine

from record_madrid_late_shadow import read_only_snapshot, rows
from weatherman.catalog import trading_airports
from weatherman.cockpit_data import read_projection
from weatherman.db import DailyActual, Forecast, ForecastSnapshot, ForecastVariantSnapshot, HourlyForecast, MarketSnapshot, Observation, TafReport
from weatherman.model_calibration_capture import plain
from weatherman.madrid_v11_early13 import prepare_sources
from weatherman.providers import polymarket_prices
from weatherman.research_wmp.archive import encode, seal, write_once
from weatherman.winter_checkpoint import (
    ZONE, MONTHS, activation, build_journal, due, outcome, record_forecast, records,
)


def read_inputs(connection, now):
    day = now.astimezone(ZONE).date()
    start = datetime.combine(day, datetime.min.time(), ZONE).astimezone(timezone.utc)
    def read(model, *conditions):
        return read_projection(connection, model, model.airport == 'LEMD', *conditions)
    return dict(airport=trading_airports()['LEMD'], target=day, captured_at=now,
        forecasts=read(Forecast, Forecast.target_date >= day-timedelta(days=100), Forecast.target_date <= day),
        actuals=read(DailyActual, DailyActual.target_date >= day-timedelta(days=120), DailyActual.target_date < day),
        observations=read(Observation, Observation.observed_at >= start-timedelta(days=2), Observation.observed_at <= now),
        hourly=read(HourlyForecast, HourlyForecast.valid_at >= start, HourlyForecast.valid_at < start+timedelta(days=1)),
        markets=read(MarketSnapshot, MarketSnapshot.target_date == day, MarketSnapshot.captured_at <= now),
        tafs=read(TafReport, TafReport.issue_time >= start-timedelta(days=2), TafReport.issue_time <= now),
        snapshots=read(ForecastSnapshot, ForecastSnapshot.target_date >= day-timedelta(days=100), ForecastSnapshot.target_date < day),
        variants=read(ForecastVariantSnapshot, ForecastVariantSnapshot.target_date >= day-timedelta(days=100), ForecastVariantSnapshot.target_date < day))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', type=Path, required=True)
    parser.add_argument('--mode', choices=('auto','audit'), default='audit')
    args = parser.parse_args()
    root = args.store / 'winter-checkpoint'
    now = datetime.now(timezone.utc)
    local = now.astimezone(ZONE)
    day = local.date().isoformat()
    run_id = os.getenv('GITHUB_RUN_ID','local')+'-'+os.getenv('GITHUB_RUN_ATTEMPT','1')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',run_id):
        raise ValueError('Unsafe run identity')
    build_journal(root, now)  # Verify immutable old evidence before any mutation.
    status, rejected = 'audit_only', None
    if args.mode == 'auto':
        if local.month in MONTHS:
            activation(root, now)
        wanted = due(now) and not any((root/k/(day+'.json')).exists() for k in ('forecasts','gaps'))
        pending = [f for f in records(root,'forecasts') if f['target_date'] < day
                   and f['target_date'] not in {o['target_date'] for o in records(root,'outcomes')}]
        settle = 6 <= local.hour < 10 and bool(pending)
        if wanted or settle:
            try:
                v11_source = None
                if wanted:
                    try:
                        v11_source = {'status':'prepared', 'prepared':prepare_sources(day)}
                    except Exception as exc:
                        v11_source = {'status':'unavailable', 'reason':getattr(exc,'reason','model_source_unavailable'),
                                      'error_class':type(exc).__name__}
                url = os.environ['DATABASE_URL']
                if url.startswith(('postgres://','postgresql://')):
                    url = 'postgresql+psycopg://'+url.split('://',1)[1]
                engine = create_engine(url, connect_args={'connect_timeout':10})
                try:
                    with read_only_snapshot(engine) as connection:
                        if wanted:
                            captured = datetime.now(timezone.utc)
                            inputs = read_inputs(connection, captured)
                            try:
                                prices = polymarket_prices(inputs['airport'], inputs['target'], attempts=1,timeout=6)
                                market = {'status':'recorded' if prices else 'missing',
                                          'price_kind':'Gamma indicative snapshot; execution not assessed',
                                          'rows':plain(prices)}
                            except Exception as exc:
                                market = {'status':'unavailable', 'error_class':type(exc).__name__, 'rows':[]}
                            status = record_forecast(root,inputs,market,run_id=run_id,
                                code_revision=os.environ.get('WINTER_CODE_REVISION','local'),v11_source=v11_source)
                        if settle:
                            for f in pending:
                                actual = rows(connection,"SELECT max_temp_c FROM daily_actuals WHERE airport='LEMD' "
                                    "AND target_date=:day AND source='stored-metar-station' LIMIT 2",
                                    {'day':date.fromisoformat(f['target_date'])})
                                if len(actual)==1:
                                    r=outcome(f,actual[0]['max_temp_c'],evaluated_at=datetime.now(timezone.utc))
                                    write_once(root/'outcomes'/(f['target_date']+'.json'),r)
                            status='outcomes_checked'
                finally:
                    engine.dispose()
            except Exception as exc:
                rejected=type(exc).__name__
                status='capture_or_evaluation_failed'
        else:
            status='already_recorded' if due(now) else 'outside_capture_window'
        if wanted or settle:
            write_once(root/'attempts'/(run_id+'.json'),seal({'target_date':day,'recorded_at':datetime.now(timezone.utc).isoformat(),
                'status':status,'error_class':rejected,'classification':'operational_attempt_not_forecast'}))
    current=datetime.now(timezone.utc)
    journal=build_journal(root,current)
    if args.mode=='auto':
        for missed in journal['coverage']['missing_days']:
            if not (root/'gaps'/(missed+'.json')).exists():
                write_once(root/'gaps'/(missed+'.json'),seal({'target_date':missed,'recorded_at':current.isoformat(),
                    'status':'no_pre_cutoff_forecast','prospective_OOS':False}))
    root.mkdir(parents=True,exist_ok=True)
    (root/'journal.json').write_text(encode(journal))
    print(json.dumps({'status':status,'error_class':rejected,'coverage':journal['coverage'],
        'prospective_OOS_days':journal['prospective_OOS_days'],'writes_production_database':False}))
    if rejected:
        raise SystemExit(2)


if __name__=='__main__':
    main()
