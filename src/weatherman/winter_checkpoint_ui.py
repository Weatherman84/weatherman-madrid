"""Read-only winter checkpoint display, using immutable forecasts only."""

from datetime import datetime, timezone
from math import floor
from statistics import mean

from .winter_checkpoint import LABEL, MONTHS, distribution, instant, ZONE


def view_for_target(journal, target):
    day = str(target)
    record = next((r for r in (journal or {}).get('forecasts',[]) if r['target_date']==day),None)
    return {'record':record,'probabilities':distribution(record['probabilities']) if record else {}}


def _time(value):
    return instant(value).astimezone(ZONE).strftime('%d.%m. %H:%M:%S') if value else '—'


def append_checkpoint(table, view, target):
    import pandas as pd
    if target.month not in MONTHS:
        return table
    row = {k:'—' for k in table.columns}
    row.update({'Checkpoint':LABEL,'Evidence':'not recorded','Freshness':'unknown'})
    r,p=view['record'],view['probabilities']
    if r:
        mode,second=r['modal'],r['runner_up']
        row.update({'Modal bucket':f'{mode} °C','Top-1 probability':f'{p[mode]:.1%}',
            'Runner-up':f'{second} °C · {p[second]:.1%}' if second is not None else '—',
            'Top-1 gap':f'{(p[mode]-p.get(second,0))*100:.1f} PP',
            'Champion center':f"{r['center_c']:.2f} °C",'Center bucket':f"{floor(r['center_c']+.5)} °C",
            'Recorded':_time(r['persisted_at']),'METAR used':_time(r['latest_metar_at']),
            'Evidence':'prospective winter research','Freshness':'recorded'})
    where=next((i for i,label in enumerate(table['Checkpoint']) if label.startswith('Late Live')),len(table))
    return pd.concat([table.iloc[:where],pd.DataFrame([row]),table.iloc[where:]],ignore_index=True)


def render(st,journal,target):
    if target.month not in MONTHS:
        return
    with st.expander('Winter Live 13:00 · Aufnahme und Auswertung'):
        st.caption('Zusätzlicher Winter-Checkpoint, Dezember–Februar. Erste gültige Aufnahme 12:50–13:00 Madrid; '
                   'tatsächlicher Informations- und Speicherzeitpunkt werden ausgewiesen. '
                   'Research only; keine automatische Ausführung oder Promotion.')
        if not journal or journal.get('status')=='unavailable':
            st.info('Winter-Journal noch nicht veröffentlicht oder derzeit nicht erreichbar. Kein gespeicherter Forecast wird ersetzt.')
            return
        age=(datetime.now(timezone.utc)-instant(journal['generated_at'])).total_seconds()
        if age>30*3600:
            st.warning('Winter-Journal seit mehr als 30 Stunden nicht aktualisiert; Abdeckung kann unvollständig sein.')
        c=journal['coverage']
        st.write(f"Aufnahme ab {c['start_date'] or 'erster automatischer Lauf ausstehend'} · {c['recorded_days']}/{c['expected_days']} "
                 f"abgeschlossene Wintertage aufgenommen · {journal['prospective_OOS_days']} ausgewertet.")
        r=view_for_target(journal,target)['record']
        if r:
            st.caption(f"Information {_time(r['input_as_of'])} · gespeichert {_time(r['persisted_at'])} Madrid.")
            market=r['market_snapshot']
            st.caption('Marktaufnahme: '+market['status']+'. Gamma-Kurse sind indikative Angaben; Ausführbarkeit ist nicht geprüft.')
            if market.get('rows'):
                st.dataframe([{k:m.get(k) for k in ('bucket_label','yes_price','best_bid','best_ask','closed','captured_at')}
                              for m in market['rows']],hide_index=True)
        if journal['outcomes']:
            scores=[o['scores']['champion_early'] for o in journal['outcomes']]
            n=len(scores)
            st.write(f"Winter-Checkpoint: {sum(s['top1'] for s in scores)}/{n} Modal-Treffer · "
                     f"{sum(s['top2'] for s in scores)}/{n} Top-2 · mittlerer Brier {mean(s['brier'] for s in scores):.4f}.")
            data=[]
            for o in journal['outcomes']:
                s=o['scores']
                data.append({'Datum':o['target_date'],'Stored-METAR-Max':o['actual'],
                    'Winter Modal-Treffer':s['champion_early']['top1'],
                    'Winter Top-2':s['champion_early']['top2'],
                    'Kontrolle Treffer':s['persistence']['top1'],
                    'Brier':s['champion_early']['brier'],
                    'Log Loss':'∞' if s['champion_early']['log_loss_infinite'] else str(round(s['champion_early']['log_loss'],5))})
            st.dataframe(data,hide_index=True)
        render_early13(st,journal,r)
        if c['missing_days']:
            st.caption('Fehlende Aufnahmen: '+', '.join(c['missing_days']))
        if journal['attempts']:
            st.dataframe([{k:a.get(k) for k in ('target_date','recorded_at','status','error_class')}
                          for a in journal['attempts'][-30:]],hide_index=True)
        st.caption('Die Tagesmaximum-Kontrolle verwendet denselben frühen METAR-Stand. '
                   'Mindestens 30 echte sequenzielle OOS-Tage plus bestandene Gütekriterien vor jeder Promotion.')


def early13_components(view):
    """Only this date's immutable 13h evidence; no borrowing from Late Live."""
    s=(view.get('record') or {}).get('v11_early13',{})
    valid=s.get('status')=='recorded'
    return {f'v11 Early 13 · {label}':{'probabilities':distribution(s[key]) if valid and active else {}}
            for label,key,active in [('Reference','reference',True),('Curve','candidate',s.get('curve_available')),
                                      ('Fallback','candidate',not s.get('curve_available'))]}


def append_early13_columns(table, view):
    for column, component in early13_components(view).items():
        p=component['probabilities']
        mode=max(p,key=lambda k:(round(p[k],12),-k)) if p else None
        table[column]=[f'{mode} °C · {p[mode]:.1%}' if p and label==LABEL else '—'
                       for label in table['Checkpoint']]
    return table


def render_early13(st,journal,record):
    st.caption('v11 Early 13 – Transfer: eingefrorene 16-Uhr-Parameter, für 13 Uhr noch nicht kalibriert. '
               'Reference = ohne Kurvenmerkmal; Curve = mit Kurvenmerkmal; Fallback = Reference bei fehlender '
               'vergleichbarer Kurve. Fehlende Modellquellen ergeben keinen Fallback. '
               'Identischer METAR-Stand wie Winter-Champion und Persistenzkontrolle; Modelleingänge können abweichen. '
               'Die bisherige 16-Uhr-Reihe wird separat weitergeführt.')
    s=(record or {}).get('v11_early13',{})
    if s.get('status')=='unavailable':
        st.info('v11 Early 13 nicht verfügbar: '+s['reason'])
    elif s.get('status')=='recorded':
        st.caption('v11 aufgenommen: '+('Curve' if s['curve_available'] else 'Fallback')+
                   ' · Information '+_time(s['input_as_of'])+' Madrid · Kohorte '+s['candidate_id']+'.')
    else:
        st.caption('Noch keine v11-Early-13-Aufnahme für diesen Tag. Keine nachträgliche Berechnung.')
    summary=(journal or {}).get('v11_early13_summary',{})
    if not summary:
        return
    st.write(f"v11 Early 13: {summary['recorded_days']} aufgenommen · {summary['paired']['resolved_days']} "
             f"ausgewertet · längste sequenzielle OOS-Reihe {summary['paired']['longest_sequential_OOS_days']} Tage.")
    rows=[]
    for cohort,group in [('Alle gepaarten Tage',summary['paired']),*summary['by_mode'].items()]:
        for name,m in group['metrics'].items():
            if not m['n']:
                continue
            rows.append({'Kohorte':cohort,'Modell':name,'N':m['n'],'Modal-Treffer':m['modal_hits'],
                'Top-2':m['top2_hits'],'Brier':m['brier'],
                'Log Loss':'∞' if m['log_loss_infinite'] else m['log_loss']})
    if rows:
        st.dataframe(rows,hide_index=True)
    results=[]
    by_day={f['target_date']:f for f in journal['forecasts']}
    for o in journal['outcomes']:
        if 'v11_early13' not in o['scores']:
            continue
        for name in ('v11_early13','v11_early13_reference','champion_early','persistence'):
            m=o['scores'][name]
            results.append({'Datum':o['target_date'],'Modus':'Curve' if by_day[o['target_date']]['v11_early13']['curve_available'] else 'Fallback',
                'Modell':name,'Modal-Treffer':m['top1'],'Top-2':m['top2'],'Brier':m['brier'],
                'Log Loss':'∞' if m['log_loss_infinite'] else m['log_loss']})
    if results:
        st.dataframe(results,hide_index=True)
    if summary['missing_days']:
        st.caption('v11-Aufnahmen fehlen: '+', '.join(summary['missing_days']))
