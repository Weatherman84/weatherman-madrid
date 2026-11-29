from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import gzip
import json
from pathlib import Path

import pytest

from scripts.analyze_opportunity_scanner import analyze
from scripts.record_opportunity_candidate import record_feed
from weatherman.opportunity_candidate import PROTOCOL, PROTOCOL_SHA256, counterfactual_forecast
from weatherman.opportunity_diagnostics import calibration, concentration, selected_cohort_diagnostics
from weatherman.opportunity_portfolio import evidence_funnel
from weatherman.opportunity_results import build_performance_views
from weatherman.opportunity_scanner import canonical_hash

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT/'research/scanner_error_audit_v1/inputs/journal-2026-11-29.json.gz'


@pytest.fixture
def journal():
    return json.loads(gzip.decompress(SNAPSHOT.read_bytes()))


def test_real_snapshot_reconciles_results_without_rewriting_history(journal):
    before = canonical_hash(journal)
    performance = build_performance_views(journal)
    funnel = evidence_funnel(journal)
    assert performance['summary'] == journal['performance']['summary']
    assert funnel['all']['resolved'] == performance['summary']['officially_settled'] == 30
    assert funnel['all']['wins'] == performance['summary']['official_wins'] == 5
    assert funnel['all']['shadow_trades'] == 30
    assert funnel['legacy_raw_record_counts']['shadow_trades'] == 34
    assert journal['shadow_resolutions'] == []
    assert canonical_hash(journal) == before


def test_repeated_derived_projection_does_not_multiply_positions(journal):
    first = build_performance_views(journal)
    projected = {**journal, 'performance': first}
    second = build_performance_views(projected)
    assert first == second
    assert selected_cohort_diagnostics(second['opportunities'])['overall']['positions'] == 30


def test_selected_probability_calibration_uses_original_position_outcomes(journal):
    diagnostics = build_performance_views(journal)['selected_cohort_diagnostics']['overall']
    c = diagnostics['official']
    assert c['scored_positions'] == 30 and c['hits'] == 5 and c['airport_days'] == 26
    assert c['mean_model_probability'] == pytest.approx(.4537991968804683)
    assert c['binary_brier'] == pytest.approx(.2122092946631171)
    assert c['probability_minus_hit_rate'] == pytest.approx(.28713253021380164)
    assert sum(b['n'] for b in c['reliability']) == 30
    assert diagnostics['execution']['net_realized_pnl_usd'] is None
    assert diagnostics['execution']['fees_confirmed_positions'] == 0
    assert diagnostics['execution']['entry_depth_confirmed_positions'] == 0


def test_outcome_bases_and_invalid_probability_have_distinct_denominators():
    rows = [{'airport': 'EHAM', 'target_date': '2026-11-01', 'model_probability': .8,
             'meteorological_status': 'METAR_COMPLETE', 'metar_hit': True,
             'official_status': 'AWAITING_OFFICIAL_RESOLUTION', 'official_win': None},
            {'airport': 'EHAM', 'target_date': '2026-11-02', 'model_probability': float('nan'),
             'meteorological_status': 'METAR_COMPLETE', 'metar_hit': False}]
    assert calibration(rows, 'metar')['scored_positions'] == 1
    assert calibration(rows, 'metar')['missing_or_invalid_probability'] == 1
    assert calibration(rows, 'official')['scored_positions'] == 0
    with pytest.raises(ValueError):
        calibration(rows, 'unknown')


def test_largest_winner_and_loss_streak_are_ordered_and_not_optimization(journal):
    details = build_performance_views(journal)['opportunities']
    high = [r for r in details if r['opportunity_status'] == 'HIGH INTEREST']
    p = concentration(high)
    assert p == concentration(list(reversed(high)))
    assert p['largest_winner_pnl_usd'] == pytest.approx(32.333333333333336)
    assert p['without_largest_winner_pnl_usd'] == pytest.approx(-16.593201769879826)
    assert p['without_largest_winner_stake_usd'] == 29
    assert p['maximum_entry_order_loss_streak'] == 12
    assert p['largest_winner_share_of_positive_pnl'] == pytest.approx(.7936482306880519)
    assert p['sensitivity_is_not_a_new_strategy']
    empty = concentration([])
    assert empty['gross_roi'] is None and empty['maximum_entry_order_loss_streak'] is None


def test_newer_official_result_revision_changes_derived_result_once(journal):
    # Existing result observations remain append-only; derive the latest version.
    p = build_performance_views(journal)
    high = next(r for r in p['opportunities'] if r.get('position_settled'))
    original = max((r for r in journal['result_observations'] if r['opportunity_id'] == high['opportunity_id']),
                   key=lambda r: (r['recorded_at'], r['result_observation_id']))
    newer = deepcopy(original)
    newer.update(result_observation_id='new-revision', recorded_at='2026-12-01T00:00:00+00:00')
    newer['official_market']['win'] = not high['official_win']
    journal['result_observations'].append(newer)
    assert evidence_funnel(journal)['resolved'] == 30
    assert evidence_funnel(journal)['wins'] == (4 if high['official_win'] else 6)


def test_amsterdam_audit_and_candidate_are_not_relabelled_as_untouched_validation(journal):
    result = analyze(journal)
    assert result['amsterdam']['bucket_error_counts'][1.] == 15
    assert result['amsterdam']['positions'] == 17 and result['amsterdam']['airport_days'] == 15
    assert result['candidate_evaluation']['EHAM']['all_retrospective']['candidate_modal_hit'] == pytest.approx(11/17)
    assert not result['candidate_protocol']['retrospective_check_is_untouched']
    assert result['candidate_evaluation']['all_high_interest']['all_retrospective']['candidate_modal_roi'] is None
    assert result['candidate_protocol']['earliest_prospective_validation_target_date'] == '2026-11-30'


def test_bias_consistent_replay_has_no_outcome_or_price_inputs(journal):
    signal = next(s for s in journal['opportunity_signals'] if s['airport'] == 'EHAM')
    f = signal['forecast']
    before = deepcopy(f)
    c = counterfactual_forecast(f)
    raw, corrected, weights = (f[k] for k in ['model_forecast_max_c', 'corrected_model_max_c', 'model_weights'])
    expected_bias = sum(weights[m]*(raw[m]-corrected[m]) for m in raw)/sum(weights.values())
    assert c['weighted_frozen_bias_c'] == pytest.approx(expected_bias)
    assert c['anchor_adjustment_c'] == pytest.approx(max(-2., min(2., f['live_anchor_adjustment_c']+.8*expected_bias)))
    assert sum(c['probability_by_bucket'].values()) == pytest.approx(1.)
    assert c['distribution_sigma_c'] == f['distribution_sigma_c']
    assert f == before and not c['automatic_execution'] and not c['automatic_promotion']
    with pytest.raises(ValueError, match='Outcome'):
        counterfactual_forecast({**f, 'actual_c': 99})
    assert counterfactual_forecast({**f, 'live_anchor_adjustment_c': 2.})['status'] == 'not_replayable'


def test_prospective_writer_cannot_backdate_or_overwrite(journal, tmp_path):
    f = deepcopy(next(s['forecast'] for s in journal['opportunity_signals'] if s['airport'] == 'EHAM'))
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    f.update(target_date='2026-11-30', generated_at=now.isoformat(), checkpoint_scheduled_at=now.isoformat(),
             weather_observed_at=(now-timedelta(minutes=30)).isoformat(), data_quality_warnings=[])
    feed = {'schema_version': 'opportunity_scanner_feed_v1', 'generated_at': now.isoformat(),
            'contains_outcomes': False, 'research_only': True, 'automatic_execution': False,
            'automatic_promotion': False, 'forecasts': [f]}
    assert record_feed(feed, tmp_path, now=now) == 1
    path = next(tmp_path.glob('*.json'))
    original = path.read_bytes()
    assert record_feed(feed, tmp_path, now=now+timedelta(seconds=10)) == 0
    assert path.read_bytes() == original
    assert json.loads(original)['protocol_sha256'] == PROTOCOL_SHA256
    with pytest.raises(ValueError, match='backdating'):
        record_feed(feed, tmp_path, now=now+timedelta(days=2))
    feed['forecasts'][0]['target_date'] = '2026-11-29'
    assert record_feed(feed, tmp_path, now=now) == 0


def test_frozen_selection_source_and_seed_are_byte_identical():
    manifest = json.loads((ROOT/'research/scanner_error_audit_v1/frozen_sources.json').read_text())
    for path, digest in manifest.items():
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest() == digest, path
    assert PROTOCOL['tunable_parameters_from_this_cohort'] == []


def test_real_journal_renders_derived_funnel_and_calibration_locally(tmp_path, monkeypatch, journal):
    from streamlit.testing.v1 import AppTest
    path = tmp_path/'journal.json'
    path.write_text(json.dumps(journal))
    monkeypatch.delenv('OPPORTUNITY_SCANNER_JOURNAL_URL', raising=False)
    monkeypatch.setenv('OPPORTUNITY_SCANNER_JOURNAL_PATH', str(path))
    app = AppTest.from_file(str(ROOT/'opportunity_scanner_app.py')).run(timeout=20)
    app.sidebar.radio[0].set_value('Ergebnisse & Performance').run(timeout=20)
    assert not app.exception, [e.message for e in app.exception]
    assert any('Kalibrierung' in h.value for h in app.subheader)
    assert any('Gebühren und Ausführbarkeit' in h.value for h in app.subheader)
    frames = [t.value for t in app.dataframe]
    funnel = next(f for f in frames if 'Stufe' in f and 'Gesamt' in f)
    assert int(funnel.loc[funnel['Stufe'] == 'Offiziell aufgelöst', 'Gesamt'].iloc[0]) == 30
    assert any('79.4%' == m.value for m in app.metric)
