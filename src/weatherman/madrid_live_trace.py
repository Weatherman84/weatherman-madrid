"""Pure display provenance; no model, database or trading changes."""


def retained_view(target, current, previous, calculated_at):
    if current is not None:
        return current, calculated_at, False
    if previous and previous[0] == target:
        return previous[1], previous[2] if len(previous) > 2 else None, True
    return None, None, False


def champion_trace(nowcast):
    """Reconcile exact centers, separating additive factors from conditioning."""
    weighted = float(nowcast.weighted_raw_mean)
    corrected = float(nowcast.corrected.mean)
    live = corrected+float(nowcast.adjustment_contributions.get('total', 0.))
    conditioned = float(nowcast.metar_conditioned_mean)
    taf = float(nowcast.taf_adjustment_c)
    final = float(nowcast.final_forecast_mean)
    values = [('Weighted raw models', weighted), ('Bias-corrected', corrected),
              ('After additive live factors', live), ('After live distribution conditioning', conditioned),
              ('After TAF center contribution', conditioned+taf), ('Champion expectation', final)]
    rows = []
    previous = None
    for label, value in values:
        rows.append({'Stage': label, 'Center °C': value,
                     'Change °C': None if previous is None else value-previous})
        previous = value
    probabilities = dict(nowcast.probabilities)
    modal = min(probabilities, key=lambda k: (-probabilities[k], k))
    floor = nowcast.observed_max
    upper = sum(p for k, p in probabilities.items() if floor is not None and k > floor)
    no_model_rise = nowcast.remaining_rise_c is not None and nowcast.remaining_rise_c <= 1e-8
    return {'rows': rows, 'modal_bucket': modal, 'modal_probability': probabilities[modal],
            'remaining_model_rise_c': nowcast.remaining_rise_c,
            'above_observed_max_probability': upper if floor is not None else None,
            'zero_model_rise_with_upper_tail': bool(no_model_rise and floor is not None and upper > 0),
            'live_contributions': {k: v for k, v in nowcast.adjustment_contributions.items() if k != 'total'}}


def render_champion_trace(nowcast):
    import pandas as pd
    import streamlit as st
    trace = champion_trace(nowcast)
    if trace['zero_model_rise_with_upper_tail']:
        st.warning(
            f"Model paths show no remaining rise, but the Champion assigns "
            f"{trace['above_observed_max_probability']:.1%} above the observed maximum. "
            "The distribution retains uncertainty and corrections; this is not additional modelled warming."
        )
    with st.expander('Why this Champion value? Exact calculation and source time', expanded=False):
        st.dataframe(pd.DataFrame(trace['rows']), hide_index=True, width='stretch')
        st.dataframe(pd.DataFrame([{'Live factor': k, 'Contribution °C': v}
                                  for k, v in trace['live_contributions'].items()]),
                     hide_index=True, width='stretch')
        st.caption(f"Remaining model rise: {trace['remaining_model_rise_c']} °C · "
                   f"Day status: {nowcast.day_status.label}. No forecast values are changed by this display.")
