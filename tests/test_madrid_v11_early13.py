"""Synthetic inputs/clocks only; none of these rows are prospective evidence."""
from copy import deepcopy
from datetime import date, timedelta
import gzip
import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

from weatherman import madrid_v11_early13 as early
from weatherman import winter_checkpoint as winter
from weatherman.madrid_late_shadow_model import predict
from weatherman.research_wmp.archive import seal, write_once
from weatherman.winter_checkpoint_ui import append_early13_columns, early13_components, view_for_target
from test_winter_checkpoint import inputs as legacy_inputs
from test_madrid_shadow_reliability import client_factory

DAY=date(2026,12,19)
NOW=winter.cutoff(DAY)-timedelta(minutes=5)
ROOT=Path(__file__).resolve().parents[1]


def inputs():
    raw=legacy_inputs()
    shift=DAY-raw['target']
    raw['target']=DAY
    raw['captured_at']=NOW
    for frame,columns in [('forecasts',('run_at','available_at','fetched_at')),('observations',('observed_at',))]:
        for column in columns:
            raw[frame][column]+=shift
    raw['forecasts']['target_date']=DAY
    return raw


def prepared():
    return early.prepare_sources(str(DAY),clock=lambda:NOW-timedelta(seconds=10),
                                 client_factory=client_factory(str(DAY),NOW-timedelta(seconds=10)))


def record(root, context=None, **kwargs):
    winter.activation(root,NOW)
    status=winter.record_forecast(root,inputs(),{'status':'missing','rows':[]},run_id='synthetic',
        code_revision='synthetic-only',clock=lambda:NOW,
        v11_source=context or {'status':'prepared','prepared':prepared()},**kwargs)
    assert status=='recorded'
    return winter.records(root,'forecasts')[0]


def test_frozen_mathematics_matches_every_legacy_parity_case_without_clock_spoofing():
    fixture=json.loads((ROOT/'tests/fixtures/madrid_late_shadow_parity.json').read_text())
    cases=fixture['cases'] if isinstance(fixture,dict) else fixture
    for case in cases:
        row=case.get('inputs',case.get('input',case))
        assert early.probability_vectors(row)==predict(row)
    assert hashlib.sha256(Path(early.late.__file__).read_bytes()).hexdigest()==early.ALGORITHM_SHA


def test_joint_forecast_is_causal_replayable_and_paired_with_exact_same_metar(tmp_path):
    r=record(tmp_path)
    s=r['v11_early13']
    assert s['status']=='recorded' and s['curve_available']
    assert 12.8<s['features']['local_hour']<13
    assert s['features']['observation_age']==25
    assert s['input_as_of']==r['input_as_of']
    assert s['observed_max']==r['observed_max']==10
    assert s['shared_input_sha256']==r['input_sha256']
    assert not early.CONTRACT['model_inputs_identical_to_champion']
    assert set(s['models'])==set(early.late.MODELS)
    core=json.loads(gzip.decompress((tmp_path/'objects'/(r['object_sha256']+'.json.gz')).read_bytes()))
    assert early.validate_full(core['v11_early13'],r)==s
    o=winter.outcome(r,12,evaluated_at=NOW+timedelta(days=1))
    assert set(o['scores'])=={'champion_early','persistence','v11_early13','v11_early13_reference'}
    write_once(tmp_path/'outcomes'/(str(DAY)+'.json'),o)
    j=winter.build_journal(tmp_path,NOW+timedelta(days=1))
    stats=j['v11_early13_summary']
    assert stats['recorded_days']==stats['paired']['resolved_days']==1
    assert stats['paired']['longest_sequential_OOS_days']==1
    assert stats['by_mode']['curve']['resolved_days']==1
    assert stats['by_mode']['fallback']['resolved_days']==0
    assert stats['paired']['metrics']['persistence']['log_loss_infinite']
    assert stats['paired']['metrics']['v11_early13']['brier']==o['scores']['v11_early13']['brier']


@pytest.mark.parametrize('bad',['missing','future_receipt','incomplete','invalid_feature'])
def test_missing_or_invalid_sources_preserve_champion_without_fake_fallback(tmp_path,bad):
    context={'status':'unavailable','reason':'model_source_unavailable'}
    if bad!='missing':
        p=prepared()
        if bad=='future_receipt':
            p['archive']['models'][0]['revalidated_at']=(NOW+timedelta(seconds=1)).isoformat()
        elif bad=='incomplete':
            p['archive']['models'].pop()
        else:
            p['forecasts'][0]['max_temp_c']+=1
        context={'status':'prepared','prepared':p}
    r=record(tmp_path,context)
    s=r['v11_early13']
    assert s['status']=='unavailable' and 'candidate' not in s
    assert winter.build_journal(tmp_path,NOW)['v11_early13_summary']['recorded_days']==0
    assert set(winter.outcome(r,12,evaluated_at=NOW+timedelta(days=1))['scores'])=={'champion_early','persistence'}
    assert r['modal'] is not None


def test_tampering_even_with_new_digest_is_detected_and_old16_inputs_rejected(tmp_path):
    r=record(tmp_path)
    bad=deepcopy(r)
    bad['v11_early13']['candidate']['10']+=.01
    bad['v11_early13']=seal({k:v for k,v in bad['v11_early13'].items() if k!='sha256'})
    bad=seal({k:v for k,v in bad.items() if k!='sha256'})
    with pytest.raises(ValueError):
        winter.validate_forecast(bad)
    with pytest.raises(ValueError):
        early.validate_sources(str(DAY),prepared(),early.late.cutoff(DAY)-timedelta(minutes=5))
    p=prepared()
    p['archive']['models'][0]['revalidated_at']=winter.cutoff(DAY).isoformat()
    with pytest.raises(ValueError):
        early.validate_sources(str(DAY),p,NOW)


def test_no_after_cutoff_or_historical_network_requests():
    def no_network(**kwargs):
        pytest.fail('A late/historical request must never be attempted')
    for at in (winter.cutoff(DAY),NOW-timedelta(hours=1),winter.cutoff('2026-12-18')-timedelta(minutes=5)):
        with pytest.raises(ValueError):
            early.prepare_sources(at.astimezone(winter.ZONE).date().isoformat(),clock=lambda:at,client_factory=no_network)


def test_future_metars_and_tafs_cannot_change_early_features():
    raw=inputs()
    observations=[{**o,'observed_at':o['observed_at'].isoformat()} for o in raw['observations'].to_dict('records')]
    base=early.build_input(str(DAY),NOW,observations,[],{},prepared())
    future={**observations[-1],'observed_at':(NOW-timedelta(minutes=4)).isoformat(),'temp_c':30}
    start,end=early.late.bounds(DAY)
    taf={'id':1,'issue_time':start.isoformat(),'available_at':(NOW+timedelta(seconds=1)).isoformat(),
         'valid_from':start.isoformat(),'valid_to':end.isoformat(),'max_temp_c':30,
         'max_temp_at':(start+timedelta(hours=15)).isoformat(),'content_hash':'synthetic'}
    result=early.build_input(str(DAY),NOW,[*observations,future],[taf],{},prepared())
    assert base['features']==result['features'] and not result['taf_present']
    assert result['observed_max']==10


def test_fallback_is_exact_reference_but_unavailable_has_no_vectors():
    raw=inputs()
    obs=[{**o,'observed_at':o['observed_at'].isoformat()} for o in raw['observations'].to_dict('records')]
    row=early.build_input(str(DAY),NOW,obs,[],{},prepared())
    row.update(curve_available=False)
    row['features']['curve_remaining_mean_c']=None
    p=early.probability_vectors(row)
    assert p['candidate']==p['reference']
    assert 'candidate' not in early.unavailable('model_source_unavailable')


def test_ui_does_not_mix_13_and_16_or_borrow_other_dates(tmp_path):
    record(tmp_path)
    j=winter.build_journal(tmp_path,NOW)
    v=view_for_target(j,DAY)
    table=pd.DataFrame({'Checkpoint':['First Live @12:00',winter.LABEL,'Late Live @16:00']})
    result=append_early13_columns(table,v)
    assert len(early13_components(v))==3
    for column in early13_components(v):
        assert result.iloc[0][column]==result.iloc[2][column]=='—'
    assert result.iloc[1]['v11 Early 13 · Curve']!='—'
    assert result.iloc[1]['v11 Early 13 · Fallback']=='—'
    assert not any(c['probabilities'] for c in early13_components(view_for_target(j,DAY-timedelta(days=1))).values())


def test_late_joint_persistence_produces_no_evidence(tmp_path):
    clocks=iter([NOW,NOW,winter.cutoff(DAY)])
    assert winter.record_forecast(tmp_path,inputs(),{},run_id='test',code_revision='test',clock=lambda:next(clocks),
        v11_source={'status':'prepared','prepared':prepared()})=='late_persistence'
    assert not winter.records(tmp_path,'forecasts')


def test_audit_runner_never_acquires_sources_or_connects_to_database(tmp_path,monkeypatch):
    import importlib.util
    import sys
    monkeypatch.syspath_prepend(str(ROOT/'scripts'))
    spec=importlib.util.spec_from_file_location('early13_runner',ROOT/'scripts/record_madrid_winter_checkpoint.py')
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    def forbidden(*args,**kwargs):
        pytest.fail('Audit must not fetch forecasts or open a database')
    monkeypatch.setattr(module,'prepare_sources',forbidden)
    monkeypatch.setattr(module,'create_engine',forbidden)
    monkeypatch.setattr(sys,'argv',['runner','--store',str(tmp_path),'--mode','audit'])
    module.main()
    j=json.loads((tmp_path/'winter-checkpoint/journal.json').read_text())
    assert j['v11_early13_summary']['recorded_days']==0
    assert not j['activation'] and not j['forecasts']


def test_app_displays_transfer_diagnostics_and_paired_scores_without_inference(tmp_path):
    from streamlit.testing.v1 import AppTest
    r=record(tmp_path)
    o=winter.outcome(r,12,evaluated_at=NOW+timedelta(days=1))
    write_once(tmp_path/'outcomes'/(str(DAY)+'.json'),o)
    j=winter.build_journal(tmp_path,NOW+timedelta(days=1))
    app=AppTest.from_string('''
import json,streamlit as st
from datetime import date
from weatherman.winter_checkpoint_ui import render
render(st,json.loads(st.session_state.journal),date(2026,12,19))
''')
    app.session_state['journal']=json.dumps(j)
    app.run(timeout=15)
    assert not app.exception
    assert any('noch nicht kalibriert' in e.value for e in app.caption)
    assert any('v11 Early 13: 1 aufgenommen' in e.value for e in app.markdown)
    assert any('v11_early13' in str(e.value) for e in app.dataframe)


def test_sequential_count_breaks_on_missing_day_and_does_not_import_legacy_evidence(tmp_path):
    r=record(tmp_path)
    o=winter.outcome(r,12,evaluated_at=NOW+timedelta(days=1))
    r2=deepcopy(r)
    r2['target_date']='2026-12-21'
    o2={**deepcopy(o),'target_date':'2026-12-21'}
    legacy={'target_date':'2026-12-18'}
    legacy_o={'target_date':'2026-12-18','scores':{}}
    s=early.summary([r,r2,legacy],[o,o2,legacy_o],{'missing_days':['2026-12-20']})
    assert s['paired']['resolved_days']==2
    assert s['paired']['longest_sequential_OOS_days']==1
    assert s['missing_days']==['2026-12-20']


def test_legacy_adapters_and_parameters_are_byte_identical():
    expected={
        'src/weatherman/madrid_late_shadow_inputs.py':'2175c8a453b073aea78f4f9fb7c5e9ebdea625cf93c06e8e27e99b1c08d6eff8',
        'src/weatherman/madrid_hourly_inputs.py':'a8da56791d142bed03c4c88135b7a287f4ef1e469f4ed6b2e2c4863dfbf9a41e',
    }
    for path,sha in expected.items():
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha
    assert early._parameters()['backoff']==.01


def test_source_requests_stop_if_clock_crosses_early_deadline(monkeypatch):
    import httpx
    from test_madrid_shadow_reliability import meta
    state={'now':NOW,'requests':0}
    def handle(request):
        assert state['now']<winter.cutoff(DAY)
        state['requests']+=1
        state['now']=winter.cutoff(DAY)
        return httpx.Response(200,json=meta(NOW))
    def factory(**kwargs):
        return httpx.Client(transport=httpx.MockTransport(handle),**kwargs)
    def serial_fetch(day, *, clock, client_factory):
        with client_factory(timeout=8,follow_redirects=True) as client:
            client.get('https://example.test/first')
            client.get('https://example.test/second')
    monkeypatch.setattr(early,'fetch_models',serial_fetch)
    with pytest.raises(ValueError):
        early.prepare_sources(str(DAY),clock=lambda:state['now'],client_factory=factory)
    assert state['requests']==1
