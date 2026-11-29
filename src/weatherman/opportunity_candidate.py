"""Isolated research challenger; never used by the frozen scanner selectors.

Daily-max station bias is applied consistently to the live anchor's model side.
This is a hypothesis about intraday bias, not a fitted -1 C correction. The exact
counterfactual is identifiable only when the archived anchor was unsaturated.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from .opportunity_feed import normal_bucket_probabilities
from .opportunity_scanner import FORBIDDEN_SELECTOR_FIELDS, canonical_hash

CANDIDATE_VERSION = 'bias_consistent_anchor_research_v1'
PROTOCOL = {
    'candidate_version': CANDIDATE_VERSION, 'research_only': True,
    'automatic_promotion': False, 'automatic_execution': False,
    'development_end_exclusive': '2026-11-15',
    'retrospective_temporal_check_end_exclusive': '2026-11-29',
    'retrospective_check_is_untouched': False,
    'earliest_prospective_validation_target_date': '2026-11-30',
    'anchor_gain': 0.8, 'anchor_cap_c': 2.0,
    'bias_source': 'raw_max_minus_frozen_corrected_max_for_each_original_model',
    'counterfactual_anchor': 'clip(original_anchor + 0.8 * weighted_bias, -2, 2)',
    'center': 'max(original_observed_max, original_pre_live_center + counterfactual_anchor)',
    'sigma': 'original_distribution_sigma_c_unchanged',
    'cohort': 'original_frozen_high_interest_positions_without_reselection',
    'saturated_anchor': 'not_replayable; never invent the uncapped residual',
    'candidate_modal_roi': 'not_identifiable_without_contemporaneous_other_bucket_quotes',
    'time_alignment': 'legacy timing retained in replay; same-observation-time correction requires raw curves',
    'tunable_parameters_from_this_cohort': [],
    'prospective_pairing': 'exact original forecast input hash; no nearby-time substitution',
    'candidate_predictions_must_precede_outcome': True,
    'minimum_new_prospective_airport_days_per_release_scope': 30,
    'prospective_metrics': ['paired_multiclass_brier', 'selected_bucket_binary_brier',
                            'selected_bucket_log_loss', 'center_mae', 'reliability', 'coverage'],
    'economic_release_requires': ['entry_fee_schedule', 'executable_depth',
                                  'decision_time_quote_provenance', 'new_bucket_prices',
                                  'independent_selected_cohort_calibration'],
}
PROTOCOL_SHA256 = canonical_hash(PROTOCOL)


def counterfactual_forecast(forecast: Mapping[str, Any]) -> dict[str, Any]:
    if FORBIDDEN_SELECTOR_FIELDS.intersection(forecast):
        raise ValueError('Outcome fields are forbidden in candidate input')
    base = {'candidate_version': CANDIDATE_VERSION, 'protocol_sha256': PROTOCOL_SHA256,
            'research_only': True, 'automatic_promotion': False, 'automatic_execution': False}
    required = ('live_anchor_adjustment_c', 'pre_live_center_c', 'observed_max_c', 'distribution_sigma_c',
                'model_forecast_max_c', 'corrected_model_max_c', 'model_weights')
    if any(forecast.get(k) is None for k in required):
        return {**base, 'status': 'not_replayable', 'reason': 'missing_immutable_input'}
    anchor = float(forecast['live_anchor_adjustment_c'])
    if not math.isfinite(anchor) or abs(anchor) >= 2.-1e-10:
        return {**base, 'status': 'not_replayable', 'reason': 'uncapped_anchor_residual_not_identifiable'}
    raw, corrected, weights = (forecast[k] for k in required[4:])
    if not raw or set(raw) != set(corrected):
        return {**base, 'status': 'not_replayable', 'reason': 'incomplete_model_set'}
    usable = {m: max(0., float(weights.get(m, 0.))) for m in raw}
    if sum(usable.values()) == 0:
        usable = dict.fromkeys(raw, 1.)
    bias = sum(usable[m]*(float(raw[m])-float(corrected[m])) for m in raw)/sum(usable.values())
    adjusted_anchor = max(-2., min(2., anchor+.8*bias))
    center = max(float(forecast['observed_max_c']), float(forecast['pre_live_center_c'])+adjusted_anchor)
    sigma = float(forecast['distribution_sigma_c'])
    if not all(math.isfinite(v) for v in (bias, center, sigma)) or sigma <= 0:
        return {**base, 'status': 'not_replayable', 'reason': 'invalid_numeric_input'}
    probabilities = normal_bucket_probabilities(center, sigma)
    modal = min(probabilities, key=lambda k: (-probabilities[k], k))
    return {**base, 'status': 'counterfactual_only', 'weighted_frozen_bias_c': bias,
            'anchor_adjustment_c': adjusted_anchor, 'forecast_center_c': center,
            'probability_by_bucket': {str(k): v for k, v in probabilities.items()},
            'modal_bucket': modal, 'distribution_sigma_c': sigma,
            'legacy_selector_and_quotes_unchanged': True}
