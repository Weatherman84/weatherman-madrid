"""Frozen v11 mathematics transferred to a separate, unvalidated 13h paper cohort.

No fitting and no modification/relabeling of the legacy 16h inference contract.
The winter recorder supplies a shared actual information time and METAR snapshot.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from math import cos, isfinite, pi, sin
from pathlib import Path
from statistics import mean, pstdev

import httpx

from . import madrid_late_shadow_model as late
from .madrid_coherent_inputs import request_params
from .madrid_hourly_inputs import CONTRACT_SHA as BASE_SOURCE_SHA, SOURCE_CLASS as BASE_SOURCE_CLASS
from .madrid_hourly_inputs import fetch_models, parse_model, revalidate_models, validate_revalidation
from .madrid_late_shadow_inputs import interpolate, observation_features
from .shadow_capture_health import CaptureRejected
from .winter_checkpoint import FLAGS, cutoff, due, distribution, instant

VERSION='madrid_v11_early13_transfer_v1'
FIRST_TARGET_DATE='2026-12-19'
ALGORITHM_SHA='0b8b39a0e7bf423330a87829e5ec2b22a4035a16050402a13125f2c1c8f901cf'
SOURCE_CLASS='live_hourly_max_day_v3_early13_v1'
CONTRACT={
    'candidate_id':VERSION, 'checkpoint':'Winter Live @13:00', 'timezone':'Europe/Madrid',
    'first_target_date':FIRST_TARGET_DATE, 'parameter_sha256':late.PARAMETER_SHA,
    'mathematics_sha256':ALGORITHM_SHA, 'base_source_contract_sha256':BASE_SOURCE_SHA,
    'source_class':SOURCE_CLASS, 'feature_clock':'actual shared Champion input_as_of, before 13:00',
    'observation_lag_minutes':5, 'maximum_observation_age_minutes':45,
    'models':list(late.MODELS), 'model_inputs_identical_to_champion':False,
    'parameters_fitted_at':'16:00; transferred unchanged; not refitted for 13:00',
    'future_curve':'all hourly times >= actual information time; interpolate at latest METAR',
    'source_receipt':'all payloads and revalidation <= shared information time < 13:00',
    **FLAGS,
}
CONTRACT_SHA=late.digest(CONTRACT)


def _parameters():
    if hashlib.sha256(Path(late.__file__).read_bytes()).hexdigest()!=ALGORITHM_SHA:
        raise ValueError('Frozen v11 mathematics changed')
    return late.load_parameters()


def validate_sources(day, prepared, as_of):
    """The reused v3 parser has a 16h limit; impose the strictly earlier limit too."""
    at=instant(as_of)
    if not due(at) or str(day)!=at.astimezone(late.ZONE).date().isoformat() or str(day)<FIRST_TARGET_DATE:
        raise CaptureRejected('outside_early13_window','Outside early-13 input contract')
    b=prepared['archive']
    raw=b.get('models',[])
    if (b.get('source_class')!=BASE_SOURCE_CLASS or b.get('source_contract_sha256')!=BASE_SOURCE_SHA
            or b.get('target_date')!=str(day) or len(raw)!=6 or {r['model'] for r in raw}!=set(late.MODELS)):
        raise ValueError('Six complete common sources required')
    forecasts, hourly, provenance=[],[],{}
    for r in raw:
        model=r['model']
        if r['request']!={**request_params(day),'models':model}:
            raise ValueError('Changed early13 model request')
        if not instant(r['received_at'])<=instant(r['revalidated_at'])<=at<cutoff(day):
            raise ValueError('Source received or revalidated after common information cutoff')
        f,h=parse_model(day,model,json.loads(r['raw_forecast_text']),json.loads(r['metadata_before_text']),
            json.loads(r['metadata_after_text']),r['received_at'])
        validate_revalidation(day,r,r['revalidated_metadata_text'],r['revalidated_at'])
        forecasts.append(f)
        hourly.extend(h)
        provenance[model]={k:f[k] for k in ('model_run_at','available_at','fetched_at')}
        provenance[model].update(revalidated_at=r['revalidated_at'],raw_source_sha256=late.digest(r))
    if forecasts!=prepared['forecasts'] or hourly!=prepared['hourly']:
        raise ValueError('Prepared model values do not reproduce the original payloads')
    return forecasts,hourly,provenance


def prepare_sources(day, *, clock=lambda:datetime.now(timezone.utc), client_factory=httpx.Client):
    """Bounded acquisition before the DB read, never a request after the deadline."""
    now=instant(clock())
    if (str(day)<FIRST_TARGET_DATE or str(day)!=now.astimezone(late.ZONE).date().isoformat()
            or not due(now) or now>=cutoff(day)-timedelta(seconds=90)):
        raise CaptureRejected('insufficient_early13_capture_time','Insufficient time for early13 sources')
    @contextmanager
    def bounded_client(**kwargs):
        # The reused legacy source adapter has a later deadline. Enforce ours
        # before EVERY request (including the second batch and revalidation).
        with client_factory(**kwargs) as client:
            class Guard:
                def get(self, *args, **kw):
                    if not due(clock()) or instant(clock())>=cutoff(day)-timedelta(seconds=2):
                        raise CaptureRejected('outside_early13_window','Early13 source deadline reached')
                    return client.get(*args, **kw)
            yield Guard()
    prepared=fetch_models(day,clock=clock,client_factory=bounded_client)
    if instant(clock())>=cutoff(day)-timedelta(seconds=30):
        raise CaptureRejected('insufficient_early13_capture_time','Source preparation finished too late')
    prepared=revalidate_models(prepared,clock=clock,client_factory=bounded_client)
    validate_sources(day,prepared,clock())
    return prepared


def build_input(day, as_of, observations, bulletins, drivers, prepared):
    at=instant(as_of)
    forecasts,hourly,provenance=validate_sources(day,prepared,at)
    start,end=late.bounds(day)
    usable={}
    for o in observations:
        observed=instant(o['observed_at'])
        if not start<=observed or observed+timedelta(minutes=5)>at:
            continue
        if not isfinite(o['temp_c']) or int(o['temp_c'])!=o['temp_c']:
            raise ValueError('Integer METAR required')
        if observed in usable and usable[observed]['temp_c']!=o['temp_c']:
            raise ValueError('Conflicting same-time METAR')
        usable[observed]={**o,'available_at':at.isoformat()}
    f=observation_features(list(usable.values()),at.isoformat(),str(day))
    if not f or not 5<=f['observation_age']<=45:
        raise CaptureRejected('stale_metar','No fresh common early13 METAR')
    values={r['model']:r['max_temp_c'] for r in forecasts}
    angle=2*pi*at.astimezone(late.ZONE).timetuple().tm_yday/365.25
    local=at.astimezone(late.ZONE)
    f.update(remaining_model_rise=drivers.get('remaining_model_rise_c'),
        model_radiation=drivers.get('model_radiation_wm2'),future_radiation=drivers.get('future_radiation_max_wm2'),
        prior_minus_observed=mean(values.values())-f['observed_max'],model_spread=pstdev(values.values()),
        season_sin=sin(angle),season_cos=cos(angle),
        local_hour=local.hour+local.minute/60+local.second/3600+local.microsecond/3_600_000_000,
        model_count=6,curve_remaining_mean_c=None)
    eligible=[t for t in bulletins if instant(t['issue_time'])<=instant(t['available_at'])<=at
              and instant(t['valid_from'])<end and instant(t['valid_to'])>start]
    taf={'status':'no_eligible_bulletin'}
    if eligible:
        t=max(eligible,key=lambda t:(instant(t['issue_time']),instant(t['available_at']),t['id']))
        present=t.get('max_temp_c') is not None and t.get('max_temp_at') and start<=instant(t['max_temp_at'])<end
        taf={k:t[k] for k in ('issue_time','available_at','content_hash')}
        taf.update(status='target_TX_available' if present else 'latest_bulletin_has_no_target_TX',
                   max_temp_c=t['max_temp_c'] if present else None,max_temp_at=t.get('max_temp_at') if present else None)
    for k in ('taf_tx_minus_known_metar_max_c','taf_tx_minus_equal_model_mean_c','taf_issue_age_hours'):
        f[k]=None
    if taf['status']=='target_TX_available':
        f.update(taf_tx_minus_known_metar_max_c=taf['max_temp_c']-f['observed_max'],
            taf_tx_minus_equal_model_mean_c=taf['max_temp_c']-mean(values.values()),
            taf_issue_age_hours=(at-instant(taf['issue_time'])).total_seconds()/3600)
    curves,reasons={},{}
    for model in late.MODELS:
        points=sorted((instant(p['valid_at']),p['temp_c']) for p in hourly if p['model']==model)
        try:
            future=max(v for t,v in points if t>=at)
            anchor=f['observed_max']-f['gap_to_max']+future-interpolate(points,f['latest_observed_at'])
            curves[model]={'remaining_rise_c':max(0,anchor-f['observed_max']),
                           'available_at':provenance[model]['fetched_at']}
        except ValueError:
            reasons[model]='missing_comparable_remaining_curve'
    active=set(curves)==set(late.MODELS)
    if active:
        f['curve_remaining_mean_c']=mean(c['remaining_rise_c'] for c in curves.values())
    return {'candidate_id':VERSION,'airport':'LEMD','target_date':str(day),'checkpoint':CONTRACT['checkpoint'],
        'checkpoint_at':cutoff(day).isoformat(),'input_as_of':at.isoformat(),'observed_max':f['observed_max'],
        'models':values,'features':f,'taf_present':taf['status']=='target_TX_available','taf_audit':taf,
        'curve_available':active,'curve_audit':{'models':curves,'missing_reasons':reasons},
        'model_provenance':provenance,'source_class':SOURCE_CLASS,
        'source_snapshot':{'observations':observations,'bulletins':bulletins,'drivers':drivers,'prepared':prepared}}


def probability_vectors(row, parameters=None):
    """Exact frozen classifier/prior/tail/backoff arithmetic, without legacy time spoofing."""
    p=parameters or _parameters()
    branch='B_plus_TAF' if row['taf_present'] else 'A_control'
    floor=row['observed_max']
    background=late.prior(p,row['models'],floor)
    def vector(model):
        q=late.classifier(model,row['features'])
        masses=distribution({floor:q.get(0,0),floor+1:q.get(1,0),
            **{floor+int(k):q.get(2,0)*v for k,v in p['reference']['shared_tail'].items()}})
        return distribution({k:(1-p['backoff'])*masses.get(k,0)+p['backoff']*background.get(k,0)
                             for k in sorted(set(masses)|set(background))})
    reference=vector(p['reference']['models'][branch])
    candidate=vector(p['candidate']['models'][branch]) if row['curve_available'] else dict(reference)
    return {'reference':reference,'candidate':candidate}


def rankings(vectors):
    result={}
    for name,p in vectors.items():
        order=sorted((k for k in p if p[k]>0),key=lambda k:(-round(p[k],12),k))
        result[name]={'modal':order[0],'runner_up':order[1] if len(order)>1 else None}
    return result


def unavailable(reason, error_class=None):
    return {'candidate_id':VERSION,'contract_sha256':CONTRACT_SHA,'status':'unavailable',**FLAGS,
            'reason':str(reason),'error_class':error_class}


def capture(inputs, current, context, *, as_of, shared_input_sha256):
    """Return compact public evidence plus full replay inputs for the durable object."""
    from .model_calibration_capture import plain
    if context.get('status')!='prepared':
        return {'public':unavailable(context.get('reason','model_source_unavailable'),context.get('error_class'))}
    observations=plain(inputs['observations'].to_dict('records'))
    bulletins=plain(inputs['tafs'].to_dict('records'))
    for t in bulletins:
        t['available_at']=t.get('first_seen_at') or t.get('collected_at')
    drivers={k:plain(current.live_features.get(k)) for k in
             ('remaining_model_rise_c','model_radiation_wm2','future_radiation_max_wm2')}
    row=build_input(inputs['target'].isoformat(),as_of,observations,bulletins,drivers,context['prepared'])
    if row['observed_max']!=current.observed_max or instant(row['features']['latest_observed_at'])!=instant(current.latest_observation_at):
        raise ValueError('Champion and v11 have different METAR information sets')
    vectors=probability_vectors(row)
    compact={k:v for k,v in row.items() if k!='source_snapshot'}
    compact['predictions']=rankings(vectors)
    compact.update(status='recorded',**FLAGS,parameter_sha256=late.PARAMETER_SHA,contract_sha256=CONTRACT_SHA,
        code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        adaptation='frozen_16h_parameters_transferred_not_refitted',shared_input_sha256=shared_input_sha256,
        v11_input_sha256=late.digest(row),**{k:{str(b):v for b,v in vec.items()} for k,vec in vectors.items()})
    compact['sha256']=late.digest(compact)
    return {'public':compact,'inputs':row}


def validate_public(s, parent):
    if (s.get('candidate_id')!=VERSION or s.get('contract_sha256')!=CONTRACT_SHA
            or any(s.get(k)!=v for k,v in FLAGS.items())):
        raise ValueError('Invalid early13 candidate identity')
    if s.get('status')=='unavailable':
        if not s.get('reason') or 'candidate' in s or 'reference' in s:
            raise ValueError('Missing source must not masquerade as a fallback')
        return s
    if (s.get('status')!='recorded' or s.get('sha256')!=late.digest({k:v for k,v in s.items() if k!='sha256'})
            or s.get('parameter_sha256')!=late.PARAMETER_SHA or s.get('source_class')!=SOURCE_CLASS
            or s.get('adaptation')!='frozen_16h_parameters_transferred_not_refitted'
            or any(s.get(k)!=parent[k] for k in ('target_date','airport','checkpoint','checkpoint_at'))
            or s['input_as_of']!=parent['input_as_of'] or s['shared_input_sha256']!=parent['input_sha256']
            or s['observed_max']!=parent['observed_max']
            or instant(s['features']['latest_observed_at'])!=instant(parent['latest_metar_at'])
            or not due(s['input_as_of']) or s['target_date']<FIRST_TARGET_DATE):
        raise ValueError('Invalid matched early13 forecast')
    if set(s['models'])!=set(late.MODELS) or set(s['model_provenance'])!=set(late.MODELS):
        raise ValueError('Incomplete early13 model set')
    at=instant(s['input_as_of'])
    if not 5<=s['features']['observation_age']<=45 or abs((at-instant(s['features']['latest_observed_at'])).total_seconds()/60-s['features']['observation_age'])>1e-8:
        raise ValueError('Early13 observation age mismatch')
    for source in s['model_provenance'].values():
        if not instant(source['model_run_at'])<=instant(source['available_at'])<=instant(source['fetched_at'])<=instant(source['revalidated_at'])<=at<cutoff(s['target_date']):
            raise ValueError('Non-causal early13 source')
    local=at.astimezone(late.ZONE)
    hour=local.hour+local.minute/60+local.second/3600+local.microsecond/3_600_000_000
    if (s['features']['local_hour']!=hour or s['features']['observed_max']!=s['observed_max']
            or s['features']['model_count']!=6 or min(distribution(s['candidate']))<s['observed_max']
            or s['curve_available']!=(set(s['curve_audit']['models'])==set(late.MODELS))):
        raise ValueError('Early13 feature clock, floor or curve status mismatch')
    curve=s['features']['curve_remaining_mean_c']
    if ((s['curve_available'] and (curve is None or abs(curve-mean(c['remaining_rise_c'] for c in s['curve_audit']['models'].values()))>1e-10))
            or (not s['curve_available'] and curve is not None)):
        raise ValueError('Early13 curve feature mismatch')
    taf=s['taf_audit']
    if s['taf_present']!=(taf['status']=='target_TX_available'):
        raise ValueError('Early13 TAF status mismatch')
    if s['taf_present'] and not instant(taf['issue_time'])<=instant(taf['available_at'])<=at:
        raise ValueError('Non-causal early13 TAF')
    vectors=probability_vectors(s)
    if s.get('predictions')!=rankings(vectors):
        raise ValueError('Early13 modal/runner-up mismatch')
    for name in ('candidate','reference'):
        actual=distribution(s[name])
        if set(actual)!=set(vectors[name]) or any(abs(actual[k]-vectors[name][k])>1e-12 for k in actual):
            raise ValueError('Frozen early13 probabilities do not reproduce')
    return s


def validate_full(full, parent):
    s=validate_public(full['public'],parent)
    if s['status']=='unavailable':
        return s
    row=full['inputs']
    if late.digest(row)!=s['v11_input_sha256']:
        raise ValueError('Early13 input hash mismatch')
    rebuilt=build_input(row['target_date'],row['input_as_of'],**row['source_snapshot'])
    if row!=rebuilt or {k:row[k] for k in row if k!='source_snapshot'}!={k:s[k] for k in row if k!='source_snapshot'}:
        raise ValueError('Early13 source snapshot does not reproduce frozen features')
    return s


def summary(forecasts, outcomes, coverage):
    """Paired prospective evidence only; legacy 16h and retrospective rows never enter."""
    by_day={r['target_date']:r for r in forecasts}
    ready=[r for r in forecasts if r.get('v11_early13',{}).get('status')=='recorded']
    results=[o for o in outcomes if o['target_date'] in by_day
             and by_day[o['target_date']].get('v11_early13',{}).get('status')=='recorded']
    def cohort(rows):
        dates=sorted(o['target_date'] for o in rows)
        longest=streak=0
        previous=None
        for day in dates:
            now=datetime.fromisoformat(day).date()
            streak=streak+1 if previous is not None and (now-previous).days==1 else 1
            longest=max(longest,streak)
            previous=now
        metrics={}
        for name in ('v11_early13','v11_early13_reference','champion_early','persistence'):
            scores=[o['scores'][name] for o in rows]
            metrics[name]={'n':len(scores),'modal_hits':sum(s['top1'] for s in scores),
                'top2_hits':sum(s['top2'] for s in scores),
                'brier':mean(s['brier'] for s in scores) if scores else None,
                'log_loss':None if not scores or any(s['log_loss_infinite'] for s in scores)
                    else mean(s['log_loss'] for s in scores),
                'log_loss_infinite':any(s['log_loss_infinite'] for s in scores)}
        return {'resolved_days':len(rows),'longest_sequential_OOS_days':longest,'metrics':metrics}
    recorded={r['target_date'] for r in ready}
    expected=[r['target_date'] for r in forecasts if r['target_date']>=FIRST_TARGET_DATE]
    missing=sorted(set(d for d in coverage['missing_days'] if d>=FIRST_TARGET_DATE) | (set(expected)-recorded))
    return {'candidate_id':VERSION,'contract_sha256':CONTRACT_SHA,**FLAGS,
        'first_target_date':FIRST_TARGET_DATE,'recorded_days':len(ready),
        'unavailable_days':sorted(set(expected)-recorded),'missing_days':missing,
        'paired':cohort(results),
        'by_mode':{mode:cohort([o for o in results if
            by_day[o['target_date']]['v11_early13']['curve_available']==active])
            for mode,active in [('curve',True),('fallback',False)]}}
