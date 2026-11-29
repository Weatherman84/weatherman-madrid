"""Offline, reproducible research; no database, order or publication calls."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import gzip
import json
import math
from pathlib import Path
from statistics import mean

from weatherman.opportunity_candidate import PROTOCOL, PROTOCOL_SHA256, counterfactual_forecast
from weatherman.opportunity_diagnostics import selected_cohort_diagnostics
from weatherman.opportunity_portfolio import evidence_funnel
from weatherman.opportunity_results import build_performance_views


def _binary_loss(p, y):
    return {'brier': (p-int(y))**2, 'log_loss': -math.log(max(1e-12, p if y else 1-p))}


def _multiclass_brier(vector, actual):
    p = {int(k): v for k, v in vector.items()}
    return sum((p.get(k, 0.)-int(k == actual))**2 for k in set(p)|{actual})


def _average(rows):
    usable = [r for r in rows if r['candidate_status'] == 'counterfactual_only']
    result = {'original_cohort_n': len(rows), 'replayable_n': len(usable),
              'unreplayable_n': len(rows)-len(usable),
              'candidate_modal_roi': None,
              'interpretation': 'fixed_original_entry_cohort; changed-bucket quotes unavailable'}
    for name in ['baseline_selected_probability', 'candidate_selected_probability', 'baseline_binary_brier',
                 'candidate_binary_brier', 'baseline_binary_log_loss', 'candidate_binary_log_loss',
                 'baseline_multiclass_brier', 'candidate_multiclass_brier',
                 'baseline_center_mae', 'candidate_center_mae', 'baseline_modal_hit', 'candidate_modal_hit']:
        part = [r[name] for r in usable if r.get(name) is not None]
        result[name] = mean(part) if part else None
    return result


def analyze(journal):
    # Freshly derived views, never the previously serialized aggregate cache.
    view = build_performance_views(journal)
    signals = {s['signal_id']: s for s in journal['opportunity_signals']}
    high = [r for r in view['opportunities'] if r['opportunity_status'] == 'HIGH INTEREST']
    cases = []
    for r in high:
        forecast = signals[r['representative_signal_id']]['forecast']
        candidate = counterfactual_forecast(forecast)
        actual = r.get('metar_maximum_c') if r.get('meteorological_status') == 'METAR_COMPLETE' else None
        y = r.get('official_win') if r.get('official_status') == 'OFFICIALLY_RESOLVED' else None
        case = {k: r.get(k) for k in ['opportunity_id', 'airport', 'target_date', 'checkpoint',
                                     'predicted_bucket', 'model_probability', 'entry_price', 'metar_maximum_c',
                                     'official_win', 'hc_classes', 'market_id', 'entry_snapshot_at', 'entry_spread', 'entry_quote_source']}
        case.update(candidate_status=candidate['status'], candidate_reason=candidate.get('reason'),
                    candidate_version=candidate['candidate_version'],
                    forecast_generated_at=forecast['generated_at'], weather_observed_at=forecast['weather_observed_at'],
                    weather_age_minutes=forecast['weather_source_age_minutes'],
                    checkpoint_delta_minutes=forecast['checkpoint_delta_minutes'],
                    original_center_c=forecast['forecast_center_c'], pre_live_center_c=forecast['pre_live_center_c'],
                    live_anchor_adjustment_c=forecast['live_anchor_adjustment_c'], observed_max_c=forecast['observed_max_c'],
                    model_forecast_max_c=forecast['model_forecast_max_c'], corrected_model_max_c=forecast['corrected_model_max_c'],
                    raw_modal_minus_actual=(r['predicted_bucket']-actual) if actual is not None else None,
                    phase='development' if r['target_date'] < PROTOCOL['development_end_exclusive'] else
                    'retrospective_temporal_check' if r['target_date'] < PROTOCOL['retrospective_temporal_check_end_exclusive'] else
                    'post_freeze_replay_not_prospective_recording')
        if candidate['status'] == 'counterfactual_only':
            p0 = float(r['model_probability'])
            p1 = sum(p for k, p in candidate['probability_by_bucket'].items()
                     if (r['bucket_low_c'] is None or int(k) >= r['bucket_low_c'])
                     and (r['bucket_high_c'] is None or int(k) <= r['bucket_high_c']))
            case.update(candidate_center_c=candidate['forecast_center_c'],
                        weighted_frozen_bias_c=candidate['weighted_frozen_bias_c'],
                        candidate_anchor_c=candidate['anchor_adjustment_c'], candidate_modal=candidate['modal_bucket'],
                        baseline_selected_probability=p0, candidate_selected_probability=p1)
            if isinstance(y, bool):
                for name, p in [('baseline', p0), ('candidate', p1)]:
                    for metric, value in _binary_loss(p, y).items():
                        case[name+'_binary_'+metric] = value
            if actual is not None and int(actual) == actual:
                case.update(baseline_center_mae=abs(forecast['forecast_center_c']-actual),
                            candidate_center_mae=abs(candidate['forecast_center_c']-actual),
                            baseline_modal_hit=int(r['predicted_bucket'] == actual),
                            candidate_modal_hit=int(candidate['modal_bucket'] == actual),
                            baseline_multiclass_brier=_multiclass_brier(forecast['probability_by_bucket'], actual),
                            candidate_multiclass_brier=_multiclass_brier(candidate['probability_by_bucket'], actual))
        cases.append(case)
    amsterdam = [c for c in cases if c['airport'] == 'EHAM']
    groups = {}
    for name, selected in [('all_high_interest', cases), ('EHAM', amsterdam),
                           ('EPWA', [c for c in cases if c['airport'] == 'EPWA']),
                           ('EPWA_HC_A', [c for c in cases if c['airport'] == 'EPWA' and 'HC-A' in c['hc_classes']])]:
        groups[name] = {'all_retrospective': _average([c for c in selected if c['phase'] in {'development', 'retrospective_temporal_check'}]),
                        'development': _average([c for c in selected if c['phase'] == 'development']),
                        'retrospective_temporal_check': _average([c for c in selected if c['phase'] == 'retrospective_temporal_check']),
                        'post_freeze_replay_not_prospective_recording': _average([c for c in selected if c['phase'] == 'post_freeze_replay_not_prospective_recording'])}
    return {'research_only': True, 'automatic_promotion': False, 'automatic_execution': False,
            'production_database_queries': 0, 'journal_generated_at': journal['generated_at'],
            'original_summary': view['summary'],
            'selected_cohort_diagnostics': selected_cohort_diagnostics(view['opportunities']),
            'legacy_funnel': journal.get('evidence_funnel'), 'corrected_funnel': evidence_funnel(journal),
            'amsterdam': {'positions': len(amsterdam), 'airport_days': len({r['target_date'] for r in amsterdam}),
                          'bucket_error_counts': dict(Counter(c['raw_modal_minus_actual'] for c in amsterdam)),
                          'metar_age_range_minutes': [min(c['weather_age_minutes'] for c in amsterdam), max(c['weather_age_minutes'] for c in amsterdam)] if amsterdam else None},
            'candidate_protocol': PROTOCOL, 'candidate_protocol_sha256': PROTOCOL_SHA256,
            'candidate_evaluation': groups, 'cases': cases,
            'release_recommendation': 'NO_RELEASE_CONTINUE_FROZEN_PROSPECTIVE_RESEARCH',
            'blockers': ['selected_probability_calibration_not_established', 'small_dependent_airport_day_sample',
                         'profit_concentration', 'entry_fee_depth_and_fill_evidence_missing',
                         'candidate_has_no_untouched_post_freeze_validation', 'same_metar_time_anchor_inputs_not_archived']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    body = args.journal.read_bytes()
    if args.journal.suffix == ".gz":
        body = gzip.decompress(body)
    result = analyze(json.loads(body))
    result['journal_sha256'] = hashlib.sha256(body).hexdigest()
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output/'analysis.json').write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    fields = ['opportunity_id', 'airport', 'target_date', 'checkpoint', 'predicted_bucket', 'metar_maximum_c',
              'raw_modal_minus_actual', 'model_probability', 'entry_price', 'official_win', 'weather_age_minutes',
              'original_center_c', 'pre_live_center_c', 'live_anchor_adjustment_c', 'weighted_frozen_bias_c',
              'candidate_status', 'candidate_center_c', 'candidate_modal', 'baseline_selected_probability',
              'candidate_selected_probability', 'phase']
    with (args.output/'cases.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        writer.writerows(result['cases'])
    print(json.dumps({'amsterdam': result['amsterdam'], 'candidate': result['candidate_evaluation'],
                      'protocol_sha256': PROTOCOL_SHA256}, indent=2))


if __name__ == '__main__':
    main()
