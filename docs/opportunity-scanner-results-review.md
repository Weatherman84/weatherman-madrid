# Opportunity Scanner – reine Anzeige- und Auswertungskorrektur

Stand: 1. Dezember 2026. Abgetrennt aus Draft #38.

Dieser Draft kann unabhängig von einer Prognoseänderung geprüft werden. Er enthält
keinen neuen Prognosekandidaten, Recorder, Scheduler oder Deployment-Schritt.

- Performance und Funnel zählen dieselben deduplizierten Positionen und jeweils
  die letzte explizite offizielle Ergebnisrevision. Im eingefrorenen Export vom
  29. November: 30 Positionen, 30 abgerechnet, 5 Gewinne; 34 rohe Trade-Einträge
  werden separat erklärt und nicht als 34 unabhängige Positionen behandelt.
- High Interest heißt „Berechneter Preisvorteil · unbestätigt“. Ausgewählte Fälle
  erhalten eigene Kalibrierung, Trefferquote und Papier-P&L nach Flughafen,
  HC-Klasse und überlappender Regel sowie Verlustserien und Gewinnkonzentration.
- Brutto-Papier-P&L, Kostenannahmen, unbekannte Gebühren, fehlende Tiefe und
  unbestätigte Ausführung bleiben getrennt. Ergebnis ohne größten Gewinner ist
  eine Sensitivitätsprüfung, keine rückwirkend optimierte Strategie.
- Die UI berechnet die abgeleiteten Ansichten neu. Rohdaten, bestehende
  Prognosen, Auswahlregeln, Biaswerte und Handelslogik bleiben unverändert.

Der komprimierte öffentliche Originalexport liegt ausschließlich als reproduzierbare
Test-Fixture bei. SHA-256 nach Dekompression:
`d3a12f6164120f395b07d38264449ff782fa91fde6a0b359230eb94e2cef10a3`.
Er wird beim App-Start nicht als Live-Datenquelle verwendet.

Die getrennte Forschungsarbeit enthält Fehleranalyse, eingefrorenen Anker-Kandidaten
und Vorbereitung neuer Amsterdam-Aufnahmen. Deren Freigabestatus bleibt NO RELEASE.
Dieser UI-Draft ändert ihn nicht. Merge, Aktivierung und Deployment sind nicht erteilt.

Prüfung: echte Export-Reconciliation, unveränderte historische Summen,
Streamlit-Rendering, getrennte Ergebnis-Nenner, Duplikat-/Revisionsbehandlung,
Kalibrierung sowie byte-identische eingefrorene Forecast-/Selector-Quelldateien.
