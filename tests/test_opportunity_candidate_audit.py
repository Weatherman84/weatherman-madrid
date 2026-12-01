from copy import deepcopy
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
from pathlib import Path

import pytest

from scripts.analyze_opportunity_scanner import analyze
from scripts.record_opportunity_candidate import record_feed
from weatherman.opportunity_candidate import PROTOCOL, PROTOCOL_SHA256, counterfactual_forecast

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT/'research/scanner_error_audit_v1/inputs/journal-2026-11-29.json.gz'


@pytest.fixture
def journal():
    return json.loads(gzip.decompress(SNAPSHOT.read_bytes()))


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
