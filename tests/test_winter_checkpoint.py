"""Synthetic checkpoint clocks and inputs are never published as forecast evidence."""

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import gzip
import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

from weatherman.catalog import trading_airports
from weatherman.research_wmp.archive import write_once
from weatherman.service import build_current_live_nowcast
from weatherman import winter_checkpoint as winter
from weatherman.winter_checkpoint_ui import append_checkpoint, view_for_target

ROOT=Path(__file__).resolve().parents[1]
DAY=date(2026,12,17)
NOW=winter.cutoff(DAY)-timedelta(minutes=5)


def inputs():
    forecasts=pd.DataFrame([{'airport':'LEMD','model':m,'run_at':NOW-timedelta(minutes=40),
        'available_at':NOW-timedelta(minutes=35),'fetched_at':NOW-timedelta(minutes=30),
        'target_date':DAY,'max_temp_c':t,'source':'open-meteo','horizon':'Live'}
        for m,t in [('ecmwf_ifs025',12),('icon_eu',12.2)]])
    observations=pd.DataFrame([{'airport':'LEMD','observed_at':NOW-timedelta(minutes=m),
        'temp_c':t,'dewpoint_c':3,'wind_kph':10,'wind_direction':200,'cloud_cover':20}
        for m,t in [(85,8),(55,9),(25,10)]])
    return dict(airport=trading_airports()['LEMD'],target=DAY,captured_at=NOW,
        forecasts=forecasts,observations=observations,
        **{k:pd.DataFrame() for k in ('actuals','hourly','markets','tafs','snapshots','variants')})


def record(root,**kwargs):
    winter.activation(root,NOW)
    status=winter.record_forecast(root,inputs(),{'status':'unavailable','rows':[]},run_id='synthetic',
        code_revision='synthetic-test-only',clock=lambda:NOW,**kwargs)
    assert status=='recorded'
    return winter.records(root,'forecasts')[0]


def test_model_is_unchanged_and_json_roundtrip_reproduces_its_probabilities(tmp_path):
    r=record(tmp_path)
    expected=build_current_live_nowcast(**winter.clean_inputs(inputs(),NOW))
    assert winter.distribution(r['probabilities'])==winter.distribution(expected.probabilities)
    assert r['input_as_of']==r['generated_at']==r['persisted_at']==NOW.isoformat()
    assert r['checkpoint']==winter.LABEL and r['automatic_execution'] is False
    p=tmp_path/'objects'/(r['object_sha256']+'.json.gz')
    core=json.loads(gzip.decompress(p.read_bytes()))
    from weatherman.model_calibration_capture import restore_replay_inputs
    replay=build_current_live_nowcast(**restore_replay_inputs(core['bundle']))
    assert winter.distribution(replay.probabilities)==winter.distribution(r['probabilities'])
    before={str(p):p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    assert winter.record_forecast(tmp_path,inputs(),{},run_id='retry',code_revision='test',
        clock=lambda:NOW,infer=lambda **k:pytest.fail('Do not overwrite'))=='already_recorded'
    assert before=={str(p):p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}


@pytest.mark.parametrize('day,expected',[('2026-12-17',True),('2027-01-02',True),('2027-02-28',True),
                                       ('2027-03-01',False),('2027-07-01',False),('2026-11-30',False)])
def test_winter_calendar_and_cutoff_are_madrid_local(day,expected):
    cut=winter.cutoff(day)
    assert winter.due(cut-timedelta(minutes=5)) is expected
    assert not winter.due(cut)
    assert not winter.due(cut-timedelta(minutes=11))
    assert cut.astimezone(winter.ZONE).hour==13


def test_input_filter_rejects_late_receipt_even_if_model_was_available_earlier():
    raw=inputs()
    raw['forecasts'].loc[0,'fetched_at']=NOW+timedelta(seconds=1)
    raw['observations']=pd.concat([raw['observations'],pd.DataFrame([{
        **raw['observations'].iloc[-1].to_dict(),'observed_at':NOW-timedelta(minutes=4),'temp_c':20}])])
    clean=winter.clean_inputs(raw,NOW)
    assert clean['forecasts'].model.tolist()==['icon_eu']
    assert clean['observations'].temp_c.max()==10
    assert raw['observations'].temp_c.max()==20


def test_late_computation_never_becomes_a_checkpoint(tmp_path):
    clocks=iter([NOW,winter.cutoff(DAY)])
    status=winter.record_forecast(tmp_path,inputs(),{},run_id='late',code_revision='test',clock=lambda:next(clocks))
    assert status=='late_generation'
    assert not winter.records(tmp_path,'forecasts')


def test_storage_crossing_cutoff_is_quarantined(tmp_path):
    clocks=iter([NOW,NOW,winter.cutoff(DAY)])
    status=winter.record_forecast(tmp_path,inputs(),{},run_id='late-disk',code_revision='test',clock=lambda:next(clocks))
    assert status=='late_persistence'
    assert not winter.records(tmp_path,'forecasts')
    assert len(list((tmp_path/'objects').glob('*.gz')))==1


def test_scoring_requires_final_stored_metar_and_genuine_next_day(tmp_path):
    r=record(tmp_path)
    with pytest.raises(ValueError,match='premature'):
        winter.outcome(r,12,evaluated_at=winter.cutoff(DAY)+timedelta(hours=1))
    o=winter.outcome(r,12,evaluated_at=NOW+timedelta(days=1))
    assert o['scores']['persistence']['brier']==2
    assert o['scores']['persistence']['log_loss_infinite']
    assert o['scores']['persistence']['log_loss'] is None
    write_once(tmp_path/'outcomes'/(DAY.isoformat()+'.json'),o)
    j=winter.build_journal(tmp_path,NOW+timedelta(days=1))
    assert j['prospective_OOS_days']==1 and winter.validate_journal(j)==j


def test_missing_days_and_first_deployment_after_cutoff_are_not_backfilled(tmp_path):
    config=winter.activation(tmp_path,winter.cutoff(DAY)+timedelta(hours=5))
    assert config['start_date']=='2026-12-18'
    c=winter.coverage(config,[],NOW+timedelta(days=3))
    assert c['missing_days']==['2026-12-18','2026-12-19']
    assert winter.build_journal(tmp_path,NOW+timedelta(days=3))['prospective_OOS_days']==0


def test_tampering_with_full_replay_object_or_forecast_fails_closed(tmp_path):
    r=record(tmp_path)
    bad=deepcopy(r)
    bad['modal']=99
    with pytest.raises(ValueError,match='digest'):
        winter.validate_forecast(bad)
    p=tmp_path/'objects'/(r['object_sha256']+'.json.gz')
    core=json.loads(gzip.decompress(p.read_bytes()))
    core['bundle']['inputs']['target']='2099-01-01'
    p.write_bytes(gzip.compress(json.dumps(core).encode()))
    with pytest.raises(ValueError,match='mismatch'):
        winter.build_journal(tmp_path,NOW)


def test_new_row_is_inserted_between_first_and_late_without_borrowing_old_days(tmp_path):
    r=record(tmp_path)
    j=winter.build_journal(tmp_path,NOW)
    table=pd.DataFrame([{'Checkpoint':label,'Modal bucket':'—'} for label in ('First Live @12:00','Late Live @16:00')])
    view=view_for_target(j,DAY)
    result=append_checkpoint(table,view,DAY)
    assert list(result.Checkpoint)==['First Live @12:00',winter.LABEL,'Late Live @16:00']
    assert result.iloc[1]['Modal bucket']==f"{r['modal']} °C"
    assert not view_for_target(j,DAY-timedelta(days=1))['probabilities']
    assert len(append_checkpoint(table,view,date(2027,7,1)))==2


def test_routine_timing_analysis_is_not_a_forecast_backtest():
    spec=importlib.util.spec_from_file_location('winter_analysis',ROOT/'scripts/analyze_madrid_winter_checkpoint.py')
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result=json.loads((ROOT/'research/madrid_winter_checkpoint_v1/observation-timing.json').read_text())
    assert result['classification']=='retrospective_observation_timing_only_not_forecast_OOS'
    assert result['stored_metar_crosscheck']=={'n':12,'matches':12,'mismatches':[]}
    assert result['summaries']['winter_dec_feb'][2]['n']==190
    assert result['summaries']['winter_dec_feb'][2]['median_minutes_until_first_final_max']==120
    assert result['recommended_clock']=='13:00'


def test_read_only_ui_never_computes_a_forecast(tmp_path):
    from streamlit.testing.v1 import AppTest
    j=winter.build_journal(tmp_path,NOW)
    app=AppTest.from_string('''
import json,streamlit as st
from datetime import date
from weatherman.winter_checkpoint_ui import render
render(st,json.loads(st.session_state.journal),date(2026,12,17))
''')
    app.session_state['journal']=json.dumps(j)
    app.run(timeout=15)
    assert not app.exception
    assert any('13:00' in e.label for e in app.expander)


def test_new_preparation_slot_keeps_other_seasons_and_meteoblue_slots_intact():
    spec=importlib.util.spec_from_file_location('checked',ROOT/'scripts/run_madrid_collector_checked.py')
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.preparation_due(datetime(2026,12,17,11,37,tzinfo=timezone.utc))
    assert not module.preparation_due(datetime(2027,7,17,10,37,tzinfo=timezone.utc))
    assert json.loads((ROOT/'config/airports.json').read_text())['LEMD']['decision_checkpoints_local'][-1]['label']=='Late Live @16:00'
