"""Read-only diagnostics on the immutable, deduplicated High-Interest cohort.

Model probabilities are scored against the originally selected market outcome.
Rule-validation accuracy is not substituted for forward calibration. Paper P&L
always uses official resolution; METAR scores have their own denominator.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import math
from statistics import mean
from typing import Any, Mapping, Sequence


def _ordered(rows):
    return sorted(rows, key=lambda r: (r['target_date'], str(r.get('triggered_at')), r['opportunity_id']))


def _probability(value):
    try:
        p = float(value)
    except (TypeError, ValueError):
        return None
    return p if math.isfinite(p) and 0 <= p <= 1 else None


def _wilson(hits, n):
    if not n:
        return None
    z = 1.959963984540054
    p = hits / n
    center = (p + z*z/(2*n)) / (1+z*z/n)
    half = z * math.sqrt(p*(1-p)/n+z*z/(4*n*n)) / (1+z*z/n)
    return [center-half, center+half]


def calibration(rows, basis):
    if basis not in {'metar', 'official'}:
        raise ValueError('Unknown outcome basis')
    status, final, outcome = (('meteorological_status', 'METAR_COMPLETE', 'metar_hit')
                              if basis == 'metar' else ('official_status', 'OFFICIALLY_RESOLVED', 'official_win'))
    completed = [r for r in rows if r.get(status) == final and isinstance(r.get(outcome), bool)]
    pairs = [(r, _probability(r.get('model_probability')), int(r[outcome])) for r in completed]
    usable = [(r, p, y) for r, p, y in pairs if p is not None]
    n = len(usable)
    hits = sum(y for _, _, y in usable)
    bins = []
    for i in range(10):
        part = [(p, y) for _, p, y in usable if min(int(p*10), 9) == i]
        if part:
            bins.append({'lower': i/10, 'upper': (i+1)/10, 'n': len(part),
                         'mean_probability': mean(p for p, _ in part), 'hit_rate': mean(y for _, y in part)})
    quotes = [(q, y) for r, _, y in usable if (q := _probability(r.get('entry_price'))) is not None]
    return {'basis': basis, 'completed_positions': len(completed), 'scored_positions': n,
            'missing_or_invalid_probability': len(completed)-n, 'hits': hits,
            'airport_days': len({(r['airport'], r['target_date']) for r, _, _ in usable}),
            'mean_model_probability': mean(p for _, p, _ in usable) if n else None,
            'expected_hits': sum(p for _, p, _ in usable) if n else None,
            'observed_rate': hits/n if n else None,
            'probability_minus_hit_rate': mean(p-y for _, p, y in usable) if n else None,
            'binary_brier': mean((p-y)**2 for _, p, y in usable) if n else None,
            'binary_log_loss': mean(-math.log(max(1e-12, p if y else 1-p)) for _, p, y in usable) if n else None,
            'ece_fixed_10_bins': sum(b['n']*abs(b['mean_probability']-b['hit_rate']) for b in bins)/n if n else None,
            'entry_ask_binary_brier': mean((p-y)**2 for p, y in quotes) if quotes else None,
            'reliability': bins, 'wilson_95_iid_position_interval': _wilson(hits, n),
            'uncertainty_note': 'Positions share airport-days; the IID interval is descriptive, not independent OOS evidence.'}


def concentration(rows):
    settled = _ordered([r for r in rows if r.get('position_settled') is True])
    pnls = [float(r['position_gross_pnl_usd']) for r in settled]
    positives = [(r, p) for r, p in zip(settled, pnls) if p > 0]
    winner = max(positives, key=lambda item: (item[1], item[0]['opportunity_id']), default=None)
    total, stake = sum(pnls), sum(float(r['position_stake_usd']) for r in settled)
    longest = streak = 0
    cumulative = peak = drawdown = 0.
    for row, pnl in zip(settled, pnls):
        streak = streak+1 if row.get('official_win') is False else 0
        longest = max(longest, streak)
        cumulative += pnl
        peak = max(peak, cumulative)
        drawdown = max(drawdown, peak-cumulative)
    without_stake = stake - float(winner[0]['position_stake_usd']) if winner else None
    without = total-winner[1] if winner else None
    return {'settled_positions': len(settled), 'gross_pnl_usd': total, 'settled_stake_usd': stake,
            'gross_roi': total/stake if stake else None,
            'positive_pnl_usd': sum(p for _, p in positives),
            'largest_winner_id': winner[0]['opportunity_id'] if winner else None,
            'largest_winner_pnl_usd': winner[1] if winner else None,
            'largest_winner_share_of_positive_pnl': winner[1]/sum(p for _, p in positives) if winner else None,
            'without_largest_winner_pnl_usd': without,
            'without_largest_winner_stake_usd': without_stake,
            'without_largest_winner_roi': without/without_stake if without_stake else None,
            'maximum_entry_order_loss_streak': longest if settled else None,
            'maximum_entry_order_drawdown_usd': drawdown if settled else None,
            'ordering': 'target_date, triggered_at, opportunity_id; not an executed cash-flow ledger',
            'sensitivity_is_not_a_new_strategy': True}


def cohort(rows):
    final = [r for r in rows if r.get('position_settled') is True]
    lags = [(datetime.fromisoformat(r['entry_snapshot_at'])-datetime.fromisoformat(r['triggered_at'])).total_seconds()
            for r in rows if r.get('entry_snapshot_at') and r.get('triggered_at')]
    return {'positions': len(rows), 'airport_days': len({(r['airport'], r['target_date']) for r in rows}),
            'metar': calibration(rows, 'metar'), 'official': calibration(rows, 'official'),
            'paper': concentration(rows),
            'execution': {'fees_confirmed_positions': sum(r.get('position_fees_included') is True for r in final),
                          'fills_confirmed_positions': sum(r.get('position_execution_confirmed') is True for r in final),
                          'entry_depth_confirmed_positions': sum(r.get('entry_depth_confirmed') is True for r in final),
                          'net_realized_pnl_usd': None,
                          'quote_timing_scored_positions': len(lags),
                          'quote_after_nominal_trigger_positions': sum(lag > 0 for lag in lags),
                          'maximum_quote_after_trigger_seconds': max(lags) if lags else None,
                          'timing_note': 'Quote timestamps can follow the stored cycle-start trigger; execution at that nominal trigger is unproven.',
                          'status': 'gross_paper_only_fees_depth_and_fills_not_verified'}}


def cost_scenarios(rows):
    """Explicit cash-cost/quote stress assumptions, not reconstructed venue fees."""
    final = [r for r in rows if r.get('position_settled') is True]
    result = []
    for extra_cost, slippage in [(0., 0.), (.01, 0.), (.03, 0.), (0., .01), (.01, .01)]:
        pnl = sum((float(r['position_stake_usd']) / min(1., float(r['entry_price'])+slippage)
                   if r['official_win'] else 0.) - float(r['position_stake_usd']) - extra_cost for r in final)
        result.append({'extra_cash_cost_per_position_usd': extra_cost, 'ask_increase_per_share': slippage,
                       'positions': len(final), 'hypothetical_pnl_usd': pnl if final else None,
                       'classification': 'assumption_only_not_actual_fee_or_execution_model'})
    return result


def selected_cohort_diagnostics(details: Sequence[Mapping[str, Any]]):
    high = [dict(r) for r in details if r.get('opportunity_status') == 'HIGH INTEREST']
    def grouped(field):
        groups = defaultdict(list)
        for r in high:
            key = '+'.join(r.get('hc_classes') or []) if field == 'hc_class' else r.get(field, 'unknown')
            groups[str(key)].append(r)
        if field == 'airport':
            from .opportunity_scanner import load_airport_config
            for airport in load_airport_config()['airports']:
                groups.setdefault(airport, [])
        return [{'group': key, **cohort(rows)} for key, rows in sorted(groups.items())]
    return {'version': 'selected_high_interest_diagnostics_v1', 'selection': 'original_frozen_HIGH_INTEREST',
            'unit': 'deduplicated_opportunity', 'selection_and_history_unchanged': True,
            'interpretation': 'calculated_unconfirmed_price_advantage',
            'overall': cohort(high), 'by_airport': grouped('airport'), 'by_hc_class': grouped('hc_class'),
            'by_checkpoint': grouped('checkpoint'), 'cost_sensitivity': cost_scenarios(high),
            'automatic_promotion': False, 'automatic_execution': False}
