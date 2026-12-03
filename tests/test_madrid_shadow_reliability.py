from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from weatherman.madrid_capture_schedule import preparation_due, prepare_models
from weatherman.madrid_coherent_inputs import parse_model as parse_v2, request_params
from weatherman.madrid_hourly_inputs import (
    SOURCE_CLASS, CONTRACT_SHA, fetch_models, parse_model, revalidate_models,
)
from weatherman.madrid_late_shadow_inputs import build_input, capture_due
from weatherman.madrid_late_shadow_journal import (
    append_record, build_journal, decision, seal, validate_decision,
)
from weatherman.madrid_late_shadow_model import MODELS, bounds, cutoff
from weatherman.madrid_late_shadow_display import table_view_for_target
from weatherman.madrid_live_trace import champion_trace, retained_view
from weatherman.shadow_capture_health import CaptureRejected
from test_madrid_late_shadow_live import sources, frozen


def raw_payload(day, maximum=21., provider_max=21.1):
    start, end = bounds(day)
    times = [int((start+timedelta(hours=i)).timestamp()) for i in range(int((end-start).total_seconds()/3600))]
    return {'hourly': {'time': times, 'temperature_2m': [maximum]*len(times)},
            'daily': {'temperature_2m_max': [provider_max]}}


def meta(at):
    return {'last_run_initialisation_time': int((at-timedelta(hours=8)).timestamp()),
            'last_run_availability_time': int((at-timedelta(hours=1)).timestamp())}


def hourly_row(day='2026-12-04'):
    day, at, src = sources(day)
    payload, metadata = raw_payload(day), meta(at)
    forecasts, hourly, archive = [], [], []
    for model in MODELS:
        f, h = parse_model(day, model, payload, metadata, metadata, at)
        forecasts.append(f)
        hourly.extend(h)
        archive.append({'model': model, 'request': {**request_params(day), 'models': model},
                        'received_at': at.isoformat(), 'raw_forecast_text': json.dumps(payload),
                        'metadata_before_text': json.dumps(metadata), 'metadata_after_text': json.dumps(metadata),
                        'revalidated_metadata_text': json.dumps(metadata), 'revalidated_at': at.isoformat()})
    src.update(forecasts=forecasts, hourly=hourly)
    row = build_input(day, at, **src)
    row.update(input_source_class=SOURCE_CLASS, coherent_input_bundle={
        'source_class': SOURCE_CLASS, 'target_date': day, 'source_contract_sha256': CONTRACT_SHA, 'models': archive})
    row['curve_audit']['source'] = SOURCE_CLASS
    return row, at


@pytest.mark.parametrize('day', ['2026-12-04', '2027-07-10', '2027-03-28', '2027-10-31'])
def test_v3_uses_same_complete_hourly_product_and_keeps_old_cohorts(day, tmp_path):
    row, at = hourly_row(day)
    assert row['curve_available']
    assert set(row['models'].values()) == {21.}
    assert {f['provider_daily_max_c'] for f in row['source_snapshot']['forecasts']} == {21.1}
    legacy = frozen('2026-11-24')
    append_record(tmp_path, 'decisions', legacy)
    old_path = tmp_path/'decisions/2026-11-24.json'
    before = old_path.read_bytes()
    r = decision(row, captured_at=at, generated_at=at+timedelta(seconds=1), run_id='v3')
    append_record(tmp_path, 'decisions', r)
    journal = build_journal(tmp_path)
    assert journal['evidence_by_input_source_class'][SOURCE_CLASS]['curve_evidence']['frozen_days'] == 1
    assert journal['evidence_by_input_source_class'][SOURCE_CLASS]['curve_evidence']['resolved_days'] == 0
    assert old_path.read_bytes() == before
    assert journal['aggregate_metrics_classification'] == 'mixed_input_versions_diagnostic_only'


def test_v2_daily_mean_is_not_silently_changed_by_v3():
    day = '2026-12-04'
    at = cutoff(day)-timedelta(minutes=7)
    p, m = raw_payload(day), meta(at)
    before = deepcopy(p)
    original, _ = parse_v2(day, MODELS[0], p, m, m, at)
    new, _ = parse_model(day, MODELS[0], p, m, m, at)
    assert p == before and original['max_temp_c'] == 21.1 and new['max_temp_c'] == 21.


def test_v3_cannot_relabel_a_pre_activation_historical_case():
    day = '2026-12-03'
    at = cutoff(day)-timedelta(minutes=7)
    with pytest.raises(CaptureRejected, match='not historical'):
        parse_model(day, MODELS[0], raw_payload(day), meta(at), meta(at), at)


@pytest.mark.parametrize('bad', ['hole', 'duplicate', 'nonfinite', 'changed_metadata', 'late_receipt'])
def test_v3_still_rejects_bad_curves_and_timestamps(bad):
    day = '2026-12-04'
    at = cutoff(day)-timedelta(minutes=7)
    p, m = raw_payload(day), meta(at)
    after = deepcopy(m)
    if bad == 'hole':
        p['hourly']['time'].pop()
        p['hourly']['temperature_2m'].pop()
    elif bad == 'duplicate':
        p['hourly']['time'][1] = p['hourly']['time'][0]
    elif bad == 'nonfinite':
        p['hourly']['temperature_2m'][0] = float('nan')
    elif bad == 'changed_metadata':
        after['last_run_initialisation_time'] += 3600
    else:
        at = cutoff(day)
    with pytest.raises(CaptureRejected):
        parse_model(day, MODELS[0], p, m, after, at)


def test_valid_digest_cannot_hide_modified_hourly_features_or_late_revalidation():
    row, at = hourly_row()
    r = decision(row, captured_at=at, generated_at=at+timedelta(seconds=1), run_id='v3')
    for key in ['features', 'revalidation']:
        changed = deepcopy(r)
        if key == 'features':
            changed['inputs']['features']['heating30'] += .1
        else:
            changed['inputs']['coherent_input_bundle']['models'][0]['revalidated_at'] = (at+timedelta(seconds=1)).isoformat()
        from weatherman.madrid_late_shadow_model import digest
        changed['input_sha256'] = digest(changed['inputs'])
        changed = seal({k: v for k, v in changed.items() if k != 'sha256'})
        with pytest.raises(ValueError):
            validate_decision(changed)


def client_factory(day, at, *, updated=False, observed=None):
    def handle(request):
        if '/static/meta.json' in request.url.path:
            if '/data/dwd_icon/' in request.url.path or '/data/dwd_icon_eu/' in request.url.path:
                return httpx.Response(307, headers={'location': str(request.url).replace('/static/', '/redirected/')})
            m = meta(at)
            if updated:
                m['last_run_initialisation_time'] += 3600
            return httpx.Response(200, json=m)
        if '/redirected/meta.json' in request.url.path:
            return httpx.Response(200, json=meta(at))
        return httpx.Response(200, json=raw_payload(day))
    def factory(**kwargs):
        if observed is not None:
            observed.append(kwargs)
        return httpx.Client(transport=httpx.MockTransport(handle), **kwargs)
    return factory


def test_real_307_redirect_path_is_followed_and_revalidation_detects_new_cycles():
    day = '2026-12-04'
    at = cutoff(day)-timedelta(minutes=7)
    observed = []
    bundle = fetch_models(day, clock=lambda: at, client_factory=client_factory(day, at, observed=observed))
    assert len(bundle['forecasts']) == 6 and all(o['follow_redirects'] for o in observed)
    checked = revalidate_models(bundle, clock=lambda: at+timedelta(seconds=1), client_factory=client_factory(day, at))
    assert all(r['revalidated_at'] for r in checked['archive']['models'])
    with pytest.raises(CaptureRejected) as exc:
        revalidate_models(bundle, clock=lambda: at+timedelta(seconds=1), client_factory=client_factory(day, at, updated=True))
    assert exc.value.reason == 'model_updated_before_capture'


@pytest.mark.parametrize('day', ['2026-12-04', '2027-07-10'])
def test_1537_heartbeat_prepares_early_but_never_captures_before_1550(day):
    cut = cutoff(day)
    current = [cut-timedelta(minutes=23)]
    calls = []
    def clock():
        return current[0]
    def sleep(seconds):
        assert seconds <= 20
        current[0] += timedelta(seconds=seconds)
    def fetch(day, clock):
        calls.append(('fetch', clock()))
        return {'prepared': True}
    def revalidate(bundle, clock):
        calls.append(('revalidate', clock()))
        return bundle
    assert preparation_due(clock()) and not capture_due(clock())
    assert prepare_models(day, fetch=fetch, revalidate=revalidate, clock=clock, sleeper=sleep) == {'prepared': True}
    assert calls == [('fetch', cut-timedelta(minutes=15)), ('revalidate', cut-timedelta(minutes=10))]
    assert capture_due(clock())


def test_late_start_fails_before_network_and_new_run_requires_a_new_fetch():
    day = '2026-12-04'
    cut = cutoff(day)
    with pytest.raises(CaptureRejected, match='time'):
        prepare_models(day, fetch=lambda *a, **k: pytest.fail('Too late for source'),
                       revalidate=None, clock=lambda: cut-timedelta(seconds=30))
    calls = []
    def fetch(day, clock):
        calls.append('fresh_fetch')
        return {}
    def revalidate(bundle, clock):
        if len(calls) == 1:
            raise CaptureRejected('model_updated_before_capture', 'changed')
        return bundle
    prepare_models(day, fetch=fetch, revalidate=revalidate, clock=lambda: cut-timedelta(minutes=6))
    assert calls == ['fresh_fetch', 'fresh_fetch']


def test_live_trace_reconciles_exported_3_december_and_keeps_modal_separate():
    n = SimpleNamespace(weighted_raw_mean=10.24888955785285, corrected=SimpleNamespace(mean=10.934143622167287),
        adjustment_contributions={'total': -.15931284189652548, 'temperature_anchor': -.044485},
        metar_conditioned_mean=10.984571579067074, taf_adjustment_c=.10658563778327129,
        final_forecast_mean=11.176023601485698, remaining_rise_c=0., observed_max=10,
        probabilities={10: .2864658, 11: .3686601, 12: .2448681, 13: .100006})
    before = deepcopy(n)
    trace = champion_trace(n)
    assert trace['rows'][-1]['Center °C'] == n.final_forecast_mean
    assert sum(r['Change °C'] or 0. for r in trace['rows']) == pytest.approx(n.final_forecast_mean-n.weighted_raw_mean)
    assert trace['modal_bucket'] == 11 and trace['zero_model_rise_with_upper_tail']
    assert n == before


def test_retained_forecast_never_gets_a_new_calculation_timestamp():
    target = '2026-12-03'
    now = cutoff(target)+timedelta(hours=3)
    old = cutoff(target)
    current = object()
    selected, at, retained = retained_view(target, None, (target, current, old), now)
    assert selected is current and at == old and retained
    assert retained_view(target, None, (target, current), now)[1] is None
    assert retained_view(target, None, ('2026-12-02', current, old), now) == (None, None, False)


def test_public_source_audit_uses_no_database_and_is_not_forecast(tmp_path, monkeypatch):
    import importlib.util
    import sys
    path = Path(__file__).resolve().parents[1]/'scripts/record_madrid_late_shadow.py'
    spec = importlib.util.spec_from_file_location('repair_capture_runner', path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setenv('V11_INPUT_SOURCE', SOURCE_CLASS)
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.setattr(m, 'probe_sources', lambda day: {'healthy_models': 6, 'classification': 'provider_health_diagnostic_not_forecast_not_oos'})
    monkeypatch.setattr(m, 'create_engine', lambda *a, **k: pytest.fail('Audit must not read Production'))
    monkeypatch.setattr(sys, 'argv', ['record', '--store', str(tmp_path), '--mode', 'audit'])
    m.main()
    j = json.loads((tmp_path/'journal.json').read_text())
    assert not j['decisions'] and j['curve_evidence']['frozen_days'] == 0
    assert j['source_health_diagnostic']['healthy_models'] == 6


def test_source_probe_is_explicitly_diagnostic_and_follows_redirects():
    from weatherman.madrid_hourly_inputs import probe_sources
    day = '2026-12-04'
    at = cutoff(day)-timedelta(minutes=7)
    report = probe_sources(day, clock=lambda: at, client_factory=client_factory(day, at))
    assert report['healthy_models'] == 6
    assert report['classification'] == 'provider_health_diagnostic_not_forecast_not_oos'
    assert report['production_database_queries'] == 0
    assert all(r['provider_daily_minus_hourly_c'] == pytest.approx(.1) for r in report['models'])


def test_actual_champion_trace_renders_without_model_or_database_access(tmp_path):
    from streamlit.testing.v1 import AppTest
    page = tmp_path/'trace.py'
    page.write_text('''from types import SimpleNamespace
from weatherman.madrid_live_trace import render_champion_trace
n=SimpleNamespace(weighted_raw_mean=10.25, corrected=SimpleNamespace(mean=10.93),
adjustment_contributions={'total':-.16,'temperature_anchor':-.04},
metar_conditioned_mean=10.98,taf_adjustment_c=.11,final_forecast_mean=11.18,
remaining_rise_c=0.,observed_max=10,probabilities={10:.29,11:.37,12:.34},
day_status=SimpleNamespace(label='Heating window open'))
render_champion_trace(n)
''')
    page_app = AppTest.from_file(str(page)).run(timeout=10)
    assert not page_app.exception
    assert any('no remaining rise' in w.value for w in page_app.warning)
    frame = page_app.dataframe[0].value
    assert frame.iloc[-1]['Center °C'] == 11.18 and len(frame) == 6


def test_ui_displays_attempt_time_and_safe_provider_failure_detail(tmp_path):
    from weatherman.shadow_capture_health import append_attempt
    append_attempt(tmp_path, day='2026-12-03', run_id='late', reason='insufficient_capture_time', details={'model': MODELS[0]})
    j = build_journal(tmp_path, as_of='2026-12-03T20:00:00Z')
    view = table_view_for_target('2026-12-03', live=j)
    assert 'started too late' in view['caption'] and 'attempt' in view['caption'] and MODELS[0] in view['caption']
    assert not view['probabilities']
