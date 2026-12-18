"""Reproducible observation-timing study, not a forecast or trading backtest."""

import argparse
import csv
from datetime import datetime, time, timedelta, timezone
import hashlib
import json
from pathlib import Path
from statistics import mean, median
from zoneinfo import ZoneInfo

ZONE=ZoneInfo('Europe/Madrid')
CLOCKS=('12:00','12:30','13:00','13:30','14:00','14:30','15:00','16:00')


def analyze(paths, exports, last_day):
    groups={}
    source_manifest=[]
    for path in paths:
        body=path.read_bytes()
        source_manifest.append({'file':path.name,'sha256':hashlib.sha256(body).hexdigest(),'bytes':len(body)})
        for r in csv.DictReader(body.decode().splitlines()):
            if r['station']!='LEMD':
                raise ValueError('Mixed station archive')
            at=datetime.fromisoformat(r['valid']).replace(tzinfo=timezone.utc).astimezone(ZONE)
            if at.month not in (11,12,1,2) or at.date().isoformat()>last_day:
                continue
            try:
                value=float(r['tmpc'])
                if not value.is_integer():
                    raise ValueError('Non-integer METAR temperature')
            except ValueError:
                continue
            groups.setdefault(at.date().isoformat(),{}).setdefault(at,set()).add(int(value))
    actuals={}
    for path in exports:
        payload=json.loads(path.read_text())
        source_manifest.append({'file':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
                                'generated_at':payload['generated_at']})
        for a in payload.get('actuals',[]):
            if a.get('source')=='stored-metar-station' and a.get('stored_metar_max_c') is not None:
                actuals[a['target_date']]=a['stored_metar_max_c']
    days=[]
    excluded=[]
    for day,times in sorted(groups.items()):
        start=datetime.combine(datetime.fromisoformat(day).date(),time(),ZONE)
        expected={start+timedelta(minutes=30*i) for i in range(48)}
        if any(len(values)!=1 for values in times.values()) or not expected.issubset(times):
            excluded.append({'target_date':day,'reason':'conflicting_or_incomplete_48_routine_reports',
                             'routine_reports':len(expected & times.keys())})
            continue
        obs=sorted((at,next(iter(values))) for at,values in times.items())
        maximum=max(v for _,v in obs)
        peak=min(at for at,v in obs if v==maximum)
        row={'target_date':day,'month':start.month,'archive_max_c':maximum,'first_max_at':peak.isoformat(),
             'routine_reports':48,'stored_metar_actual':actuals.get(day),
             'stored_metar_agrees':actuals[day]==maximum if day in actuals else None,'checkpoints':{}}
        for clock in CLOCKS:
            h,m=map(int,clock.split(':'))
            cut=start.replace(hour=h,minute=m)
            known=max(v for at,v in obs if at<=cut-timedelta(minutes=5))
            row['checkpoints'][clock]={'known_max_c':known,'further_rise_c':maximum-known,
                'maximum_already_known':known==maximum,'minutes_until_first_final_max':(peak-cut).total_seconds()/60}
        days.append(row)
    summaries={}
    for name,part in (
        ('winter_dec_feb',[d for d in days if d['month'] in (12,1,2)]),
        ('current_nov_dec_2026',[d for d in days if d['target_date']>='2026-11-01']),
        ('current_dec_2026',[d for d in days if d['target_date']>='2026-12-01'])):
        metrics=[]
        for clock in CLOCKS:
            rows=[d['checkpoints'][clock] for d in part]
            metrics.append({'clock':clock,'n':len(rows),
                'already_final_rate':mean(r['maximum_already_known'] for r in rows) if rows else None,
                'mean_further_rise_c':mean(r['further_rise_c'] for r in rows) if rows else None,
                'median_minutes_until_first_final_max':median(r['minutes_until_first_final_max'] for r in rows) if rows else None,
                'at_least_90_minute_lead_rate':mean(r['minutes_until_first_final_max']>=90 for r in rows) if rows else None})
        summaries[name]=metrics
    matched=[d for d in days if d['stored_metar_agrees'] is not None]
    return {'classification':'retrospective_observation_timing_only_not_forecast_OOS',
        'research_only':True,'automatic_promotion':False,'automatic_execution':False,
        'last_complete_day':last_day,'availability_assumption':'observation time plus five minutes; historical receipt unknown',
        'quality_policy':'all 48 Madrid-local half-hour routine reports required; conflicting timestamps excluded',
        'candidate_clocks':CLOCKS,'recommended_clock':'13:00','recommendation_status':'meteorological_tradeoff_not_proven_market_optimum',
        'market_price_coverage':'not established; legacy history HTTP 410, v2 history HTTP 403 on three sampled dates',
        'sources':source_manifest,'excluded_days':excluded,'complete_days':len(days),'summaries':summaries,
        'stored_metar_crosscheck':{'n':len(matched),'matches':sum(d['stored_metar_agrees'] for d in matched),
                                  'mismatches':[d['target_date'] for d in matched if not d['stored_metar_agrees']]},
        'days':days}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--iem',type=Path,action='append',required=True)
    p.add_argument('--export',type=Path,action='append',default=[])
    p.add_argument('--last-day',required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    result=analyze(args.iem,args.export,args.last_day)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,sort_keys=True,indent=2,allow_nan=False)+'\n')
    print(json.dumps({k:result[k] for k in ('complete_days','stored_metar_crosscheck','summaries')}))


if __name__=='__main__':
    main()
