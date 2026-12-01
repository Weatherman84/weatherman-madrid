"""Display derived evidence without changing frozen selection or raw history."""
import pandas as pd
import streamlit as st


def _pct(x):
    return f'{x:.1%}' if x is not None else '—'


def _money(x):
    return f'${x:+.2f}' if x is not None else '—'


def render_selected_diagnostics(performance):
    diagnostics = performance.get('selected_cohort_diagnostics')
    if not diagnostics:
        st.info('Kalibrierung der ausgewählten High-Interest-Fälle noch nicht verfügbar.')
        return
    overall = diagnostics['overall']
    st.subheader('High-Interest-Kalibrierung · tatsächlich ausgewählte Fälle')
    basis = st.selectbox('Kalibrierungsziel', ['Offizielle Marktauflösung', 'Finales METAR-Maximum'])
    key = 'official' if basis == 'Offizielle Marktauflösung' else 'metar'
    c = overall[key]
    columns = st.columns(4)
    columns[0].metric('Ø Modellwahrscheinlichkeit', _pct(c['mean_model_probability']))
    columns[1].metric('Beobachtete Trefferquote', _pct(c['observed_rate']))
    columns[2].metric('Erwartete / tatsächliche Treffer', f"{c['expected_hits']:.1f} / {c['hits']}" if c['scored_positions'] else '—')
    columns[3].metric('Fälle / Flughafen-Tage', f"{c['scored_positions']} / {c['airport_days']}")
    st.caption('Bewertet wird das ursprünglich ausgewählte Markt-Bucket. Historische Regelquoten ersetzen diese Kalibrierung nicht. '
               'Mehrere Checkpoints desselben Flughafen-Tags sind abhängig; keine Freigabe aus dieser kleinen Stichprobe.')
    if c['reliability']:
        st.dataframe(pd.DataFrame(c['reliability']).rename(columns={
            'lower': 'P von', 'upper': 'P bis', 'n': 'Fälle',
            'mean_probability': 'Ø Modell-P', 'hit_rate': 'Trefferquote'}), hide_index=True, width='stretch')
    st.caption(f"Binärer Brier: {c['binary_brier']:.4f} · Log Loss: {c['binary_log_loss']:.4f} · "
               f"Kalibrierungsfehler (10 feste Bins): {c['ece_fixed_10_bins']:.4f}" if c['scored_positions'] else 'Noch keine abgeschlossenen Fälle.')

    st.subheader('High Interest · Ergebnis nach Flughafen und Regelklasse')
    for field, label in [('by_airport', 'Flughafen'), ('by_hc_class', 'HC-Kombination')]:
        rows = []
        for group in diagnostics[field]:
            p, m = group['paper'], group[key]
            rows.append({label: group['group'], 'Positionen': group['positions'], 'Abgerechnet': p['settled_positions'],
                         'Trefferquote': _pct(m['observed_rate']), 'Ø Modell-P': _pct(m['mean_model_probability']),
                         'Brutto-Papier-P&L': _money(p['gross_pnl_usd']) if p['settled_positions'] else '—',
                         'Brutto-Papier-ROI': _pct(p['gross_roi']),
                         'Längste Verlustserie': p['maximum_entry_order_loss_streak'],
                         'Ohne größten Gewinner': _money(p['without_largest_winner_pnl_usd'])})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width='stretch')
    st.caption('HC-Kombinationen zählen jede deduplizierte Position genau einmal. Einzelregel-Diagnosen weiter unten können überlappen.')

    st.subheader('Gewinnkonzentration und Verlustserien')
    p = overall['paper']
    columns = st.columns(4)
    columns[0].metric('Größter Papiergewinner', _money(p['largest_winner_pnl_usd']))
    columns[1].metric('Anteil an positiven Gewinnen', _pct(p['largest_winner_share_of_positive_pnl']))
    columns[2].metric('P&L ohne größten Gewinner', _money(p['without_largest_winner_pnl_usd']))
    columns[3].metric('Längste Verlustserie', p['maximum_entry_order_loss_streak'] if p['settled_positions'] else '—')
    st.caption('Ohne größten Gewinner ist eine Sensitivitätsprüfung, keine neue Handelsstrategie. '
               'Die Verlustserie folgt der Reihenfolge Zieltag/Signalzeit; dies ist kein tatsächlich ausgeführtes Cashflow-Konto.')
    st.subheader('Gebühren und Ausführbarkeit · separat')
    e = overall['execution']
    st.dataframe(pd.DataFrame([{
        'Abgerechnete Papierpositionen': p['settled_positions'], 'Gebühren bestätigt': e['fees_confirmed_positions'],
        'Einstiegsmenge im Orderbuch bestätigt': e['entry_depth_confirmed_positions'],
        'Ausführung bestätigt': e['fills_confirmed_positions'], 'Realisierter Netto-P&L': 'nicht nachgewiesen'}]),
        hide_index=True, width='stretch')
    st.caption('Ein damaliger Ask und aggregierte Marktliquidität beweisen keinen Fill über $1. '
               'Historische Gebührenparameter und Orderbuchmengen fehlen; unbekannte Gebühren werden nicht als null ausgegeben.')
    if e['quote_timing_scored_positions']:
        st.caption(f"Zeitstempelprüfung: Bei {e['quote_after_nominal_trigger_positions']}/{e['quote_timing_scored_positions']} Positionen liegt die gespeicherte Quote nach der nominellen Signalzeit; "
                   f"größter Versatz {e['maximum_quote_after_trigger_seconds']/60:.1f} Minuten. Ein Fill zur nominellen Signalzeit ist damit nicht belegt.")
    with st.expander('Kosten-/Kurs-Sensitivität · ausschließlich Annahmen'):
        st.dataframe(pd.DataFrame(diagnostics['cost_sensitivity']).drop(columns=['classification']).rename(columns={
            'extra_cash_cost_per_position_usd': 'Zusätzliche Kosten je Position $',
            'ask_increase_per_share': 'Ask-Aufschlag je Anteil $', 'positions': 'Fälle',
            'hypothetical_pnl_usd': 'Hypothetischer P&L $'}), hide_index=True, width='stretch')
        st.caption('Keine Rekonstruktion tatsächlicher Börsengebühren oder historischer Ausführungen.')
