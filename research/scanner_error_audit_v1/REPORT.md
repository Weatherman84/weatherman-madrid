# Opportunity Scanner – Fehleranalyse und Entwicklungskandidat

Stand: 29. November 2026. `research_only=true`, `automatic_promotion=false`, `automatic_execution=false`.

**Freigabeempfehlung: Kein belastbarer Handelsvorteil nachgewiesen; keine Handels- oder Modellfreigabe.** Ein isolierter, unverändert parametrisierter Anker-Kandidat verbessert die meteorologischen Prognosen rückblickend. Seine Kalibrierung auf den ausgewählten Positionen reicht weiterhin nicht aus; neue Bucket-Preise und eine unberührte prospektive Prüfung fehlen. Warschau/HC-A bleibt ein Forschungskandidat.

Dieser Auftrag ändert ausschließlich Auswertungen/Anzeige und bereitet separaten Research-Code vor. Die aktiven Regeln, Policy, Forecast-Erzeugung, Kalibrierungs-Seeds und gespeicherte Historie bleiben unverändert. Kein Trade, keine Produktions-DB-Abfrage, kein Merge und kein Deployment. Die Anzeigeänderungen befinden sich nur im Draft-PR.

## Quellen und feste Grundgesamtheit

- Geprüfter Ausgangscode: Main-Commit `cf11b3d97f0f49c47c99f43905a0bb5c1b011483`.
- Journal erzeugt am 29.11.2026 um 16:58:15 Madrid: 156 rohe Signale, 156 Markt-Snapshots, 34 rohe Papier-Trade-Datensätze, 927 Ergebnisbeobachtungen und **0** Einträge in der alten `shadow_resolutions`-Tabelle.
- Nach unveränderter bestehender Deduplizierung: 112 Forecast-Opportunities insgesamt, davon **30 High-Interest-Positionen** auf 26 Flughafen-Tagen; 30 offiziell abgeschlossen, 5 gewonnen. Zeitraum der High-Interest-Zieltermine: 20.10.–28.11.2026.
- Archivierter Originalstand: `inputs/journal-2026-11-29.json.gz` (verlustfrei komprimiert; nachfolgender Hash bezieht sich auf die Originalbytes), SHA-256 `d3a12f6164120f395b07d38264449ff782fa91fde6a0b359230eb94e2cef10a3`. Der Worker-Download stimmt bytegleich mit dem GitHub-Actions-Artefakt des Runs `46281308217` überein.
- Ergänzend wurden die aktuellen Gamma-Metadaten der 15 Amsterdam-Events gelesen. `inputs/eham-market-metadata-2026-11-29.json` enthält Quellen, Abrufzeiten, Vertragsmerkmale und Text-Hashes. Diese nachträglichen Metadaten sind ausdrücklich **keine** beim Einstieg archivierten Vertrags-/Gebühren-Snapshots.
- Rohdaten und Quellen-Hashes stehen in `MANIFEST.json`, unveränderte Selector-/Seed-Dateien in `frozen_sources.json`. Es wurden keine historischen Wettermodellantworten nachträglich als damalige Forecast-Snapshots beschafft.

## 1. Amsterdam zuerst: Befund und Ursachen

### Einzelfallnachweis

17 deduplizierte High-Interest-Positionen auf 15 Flughafen-Tagen: **1 Treffer**, 15 Prognosen exakt **+1 °C** über dem späteren METAR-Maximum, ein Fall **−2 °C**. Vollständige Falltabelle einschließlich Modell-Maxima, Korrekturen und Anker steht in `results/analysis.json`; kompakter Export in `results/cases.csv`.

**Station/Bucket – im Code und Datensatz belegt:**

- Scannerstation und Koordinatenkonfiguration sind Amsterdam-Schiphol **EHAM**, Zeitzone Europe/Amsterdam, Ganzzahl-Buckets in Celsius.
- Die 15 nachträglich gelesenen Event-Verträge nennen ebenfalls EHAM. Die gespeicherten Markt-IDs lassen sich den erwarteten Events zuordnen; die exakten Frage-Buckets stimmen mit den gewählten Buckets überein.
- In den 17 Positionen widerspricht die offizielle Gewinn-/Verlustbewertung der METAR-Bewertung nicht. Auch über sämtliche 30 High-Interest-Positionen gibt es hier keinen Bewertungsunterschied.
- Es gibt damit keinen belegten systematischen +1-Grad-Zuordnungsfehler zwischen Station und Bucket in dieser Kohorte. Das zertifiziert keine universelle Gleichheit von METAR-Actual und Settlement.

**Weiterhin begrenzt:** Die heute gelesenen Vertragstexte unterscheiden sich zwischen Terminen. Bei 13/15 Events werden Routineberichte, SPECI-Ausschluss, T-Remark-Präzision und Half-up-Rundung ausdrücklich beschrieben; bei zwei älteren Texten wird diese konkrete Formulierung nicht gefunden. Der bestehende meteorologische Collector wertet dagegen die normalisierten Temperaturfelder aus und übernimmt nicht vollständig diese marktbezogene Rohbericht-Semantik. Ein alter Original-Vertragsstand sowie alle damaligen Rohberichte sind im Einstiegsjournal nicht archiviert. Präzisions-, SPECI- und Korrekturregeln sind daher gesondert zu versionieren; aus der aktuellen Übereinstimmung darf keine pauschale Settlement-Freigabe folgen.

### Modellkorrektur und Live-Anker

**Im Quellcode nachgewiesen:**

1. Die drei gemeinsamen Modelle sind ECMWF IFS025, GFS Global und ICON Global. Der Feed verwendet je gültiger Stunde Forecasts mit festem 24-Stunden-Vorlauf; das sind nicht drei frischeste synoptische Läufe.
2. Die Tagesmaxima werden korrigiert: `raw_max − frozen_bias`.
3. Der Live-Anker vergleicht die aktuelle Messung anschließend mit **unkorrigierten** stündlichen Modellwerten: `clip(0.8 × (METAR − raw_model_now), −2, +2)`.
4. Dieser Anker wird auf den bereits korrigierten Tagesmittelwert addiert. Eine bekannte Kaltabweichung des Rohmodells kann dadurch nochmals als positiver Live-Aufschlag wirken.

Amsterdam-Seed, vor der Forward-Kohorte am 08.10. eingefroren: ECMWF-Bias −1,25 °C, GFS +0,10 °C, ICON −0,55 °C. Die damaligen Gewichte ergeben einen gewichteten Bias von **−0,66090 °C**. Eine konsistente Anwendung derselben Korrektur auf den Modellteil des Ankers verändert den ungesättigten Anker algebraisch um **−0,52872 °C**. Dieser Wert wird aus den eingefrorenen Modell-Biases/Gewichten berechnet; er wurde nicht an den 17 Fehlerfällen angepasst.

**Daten unterstützen den Mechanismus:**

- 21.10., Peak−120: vor Live 13,080 °C, Anker +0,541, Center 13,621, Modal 14, Actual 13. Der konsistente Kandidat liegt bei 13,092 °C, Modal 13.
- 22.10. bleibt ein Gegenfall: Actual 14, alter Center 12,428. Der Kandidat liegt noch tiefer und behebt den Fehler nicht.
- Der einzige bisherige Amsterdam-Gewinner am 09.11. wird vom Kandidaten verfehlt. Die Verbesserung ist ausdrücklich keine universelle Korrektur.

### Aktualität und Zeitpunkt

- Das Alter der letzten verwendeten Amsterdam-Messung beträgt 12,6–27,8 Minuten; ein METAR-Alter über der vorhandenen 90-Minuten-Grenze erklärt die 17 Fälle nicht.
- Die feste 24h-Modellführung und die bis 08.10. eingefrorenen 90-Tage-Kalibrierungswerte sind älter als die aktuelle Wetterlage. Ein frisches METAR-Label beweist keine frische Modellführung oder Herbst-/Winter-Kalibrierung.
- Der Stundenwert wird im Originalcode nahe der nominellen Forecast-Zeit ausgewählt, während die Messung älter ist. Diese beiden Temperaturen werden also nicht zuverlässig am selben Zeitpunkt verglichen. Die ursprünglichen Stundenkurven am genauen METAR-Zeitpunkt sind im unveränderlichen Signal-Snapshot nicht enthalten. Eine saubere nachträgliche Interpolation ist deshalb nicht möglich und wurde nicht erfunden.
- Zusätzlich liegen bei **29/30** High-Interest-Positionen die archivierten Quote-Zeitstempel **nach** der gespeicherten nominellen Signalzeit, maximal **512 Sekunden**. `build_live_feed` setzt die Zeit beim Zyklusstart; die Markt-/Orderbuchabfragen folgen später. Die Altersfunktion begrenzt negative Alterswerte auf null. Das ist kein Beweis eines zukünftigen Informationszugriffs bei der tatsächlichen späteren Berechnung, aber ein Beweis, dass ein Einstieg zur nominellen Signalzeit nicht belegt ist. Für neue Daten müssen Zyklusstart, Empfang, tatsächliche Entscheidung und Quote-Zeit getrennt gespeichert werden. Die Draft-Anzeige macht den Versatz sichtbar, ohne alte Zeitstempel umzuschreiben.

## 2. Kalibrierung der tatsächlich ausgewählten High-Interest-Fälle

Bewertet wird die Wahrscheinlichkeit des **damals gewählten Markt-Buckets**, gegen das offizielle Ergebnis. METAR-Scores werden separat mit eigenem Abschlussstatus ausgewiesen; in dieser eingefrorenen Kohorte stimmen beide Ziele überein.

| Kennzahl | Ergebnis |
|---|---:|
| Positionen / Flughafen-Tage | 30 / 26 |
| Mittlere Modellwahrscheinlichkeit | 45,38 % |
| Erwartete Treffer laut Modell | 13,61 |
| Tatsächliche Treffer | 5 / 30 = 16,67 % |
| Überprognose der Trefferwahrscheinlichkeit | +28,71 Prozentpunkte |
| Binärer Brier | 0,21221 |
| Binärer Log Loss | 0,61694 |
| ECE, zehn vorher festgelegte Bins | 0,28713 |
| Brier des damaligen Ask als Vergleichswert | 0,11719 |

Die historische Regelquote ist eine andere Grundgesamtheit. `min(Modell-P, historische Regelquote)` ist kein empirischer Nachweis einer konservativen Wahrscheinlichkeit für die preisgefilterte High-Interest-Selektion. Der Ask-Vergleich ist rein deskriptiv und beweist seinerseits keine Markt-Kalibrierung außerhalb dieser ausgewählten Stichprobe.

Reliability der gewählten Positionen:

| Modell-P-Bereich | N | Ø Modell-P | Trefferquote |
|---|---:|---:|---:|
| 30–<40 % | 2 | 39,46 % | 0 % |
| 40–<50 % | 20 | 43,55 % | 10,0 % |
| 50–<60 % | 8 | 51,43 % | 37,5 % |

Ein einfaches IID-Wilson-Intervall für 5/30 beträgt 7,34–33,56 %. Positionen desselben Flughafen-Tags sind jedoch abhängig; dieses Intervall wird deshalb nur deskriptiv ausgegeben, nicht als unabhängiger Freigabenachweis. Kalibrierung, Prognosefehler und Preisvorteil werden nicht vermischt.

## 3. Papier-P&L, Konzentration und Ausführbarkeit

Nominal jeweils $1 je deduplizierter High-Interest-Position, zum archivierten Ask; nur offiziell aufgelöste Märkte zählen zum Papier-P&L.

| Flughafen | N | Treffer | Brutto-Papier-P&L | Brutto-ROI |
|---|---:|---:|---:|---:|
| EHAM | 17 | 1 | −$14,22 | −83,66 % |
| EPWA | 10 | 4 | +$32,96 | +329,62 % |
| EDDM | 2 | 0 | −$2,00 | −100 % |
| LTAC | 1 | 0 | −$1,00 | −100 % |
| LEMD | 0 | — | — | — |
| LTFM | 0 | — | — | — |
| **Gesamt** | **30** | **5** | **+$15,74** | **+52,47 %** |

| HC-Klasse | N | Treffer | Brutto-Papier-P&L |
|---|---:|---:|---:|
| HC-A | 5 | 3 | +$35,64 |
| HC-B | 25 | 2 | −$19,90 |

Die Klassentabelle verwendet disjunkte HC-Kombinationen deduplizierter Positionen; die Einzelregel-Diagnosen können dieselbe Position mehrfach enthalten und dürfen nicht als Portfolio addiert werden.

**Konzentration:** Der größte Gewinner ist EPWA am 13.11., Peak−30, Kaufpreis 0,03; Papiergewinn **+$32,33**. Er liefert **79,36 % aller positiven Gewinnbeiträge**. Ohne genau diese Position: **−$16,59 auf $29 Einsatz, −57,22 % ROI**. Das ist eine Sensitivitätsprüfung, keine optimierte Ausschlussstrategie. Die längste Verlustserie im Gesamtportfolio beträgt 12 Positionen, im HC-B-Teil 13. Die Reihenfolge ist Zieltag/Signalzeit/Opportunity-ID; dies ist kein ausgeführtes Cashflow-Konto.

**Warschau/HC-A:** Nur fünf Positionen auf fünf Flughafen-Tagen, 3 Treffer. Der größte Gewinner liefert 85,91 % der positiven Beiträge dieser Klasse. Ohne ihn verbleiben +$3,30 bei vier Positionen. Das bleibt eine sehr kleine, vom Einzeltreffer beeinflusste Stichprobe und rechtfertigt keine Freigabe. Zudem enthält die spätere zeitliche Kontrollperiode für EPWA/HC-A nur einen Fall.

**Gebühren und Ausführung:** Für 0/30 Positionen sind damalige Gebührenparameter, ausreichende Einstiegsmenge im Orderbuch oder echte Ausführungen bestätigt. Aggregierte Gamma-Liquidität ist keine Tiefe am Best Ask. Die aktuell gelesenen 15 Amsterdam-Märkte weisen `feesEnabled=true` auf; das ist kein zeitgenössischer Gebührennachweis des Einstiegs. Die offiziellen Gebührenseiten unterscheiden Gebühren nach Markt und Zeitpunkt; es wird deshalb weder pauschal Gebührenfreiheit noch ein rückwirkend erfundener Satz angesetzt. Ein realisierter Netto-P&L bleibt `null`/„nicht nachgewiesen“.

Die Anzeige enthält zusätzliche reine Kosten-/Ask-Stress-Szenarien. Sie sind ausdrücklich Annahmen, kein historisches Gebühren- oder Fill-Modell. Bei einem Wechsel des Prognose-Buckets sind die hierfür damals handelbaren Preise nicht gespeichert; daraus wird **kein Kandidaten-ROI** berechnet.

## 4. Widerspruch „30 abgerechnet / 0 resolved“

**Ursache belegt:** `build_performance_views` nutzt die jüngste offizielle `result_observations`-Version je deduplizierter Opportunity. Der alte Funnel las ausschließlich `shadow_resolutions`, eine andere und hier leere Tabelle. Zusätzlich vermischte der Funnel rohe Trades mit überlappenden Regeln (34) und deduplizierte Positionen (30).

Die Draft-Korrektur verwendet für Funnel und Performance denselben abgeleiteten Positionsbestand und dieselben offiziellen Ergebnisbeobachtungen:

- 30 deduplizierte High-Interest-Papierpositionen → 30 offiziell abgerechnet → 5 Gewinne.
- 34 rohe Trade-Datensätze und 0 alte Resolution-Datensätze bleiben als separat beschriftete Rohzähler erhalten.
- Die Root-/Heute-/30-Tage-Zähler verwenden dieselbe Zähleinheit. Der Periodenbezug ist der Journalstand mit jeweiligem lokalen Flughafen-Zieltag.
- Die UI berechnet die abgeleiteten Ansichten auch bei einem älteren serialisierten Aggregat neu. Kein historisches Signal, Markt-Snapshot, Trade oder Ergebnis wird dadurch überschrieben.

## 5. Getesteter, getrennt eingefrorener Kandidat

Version `bias_consistent_anchor_research_v1`, vollständige Definition/Hash in `PROTOCOL.json`. Koeffizient 0,8, Kappung ±2 °C, ursprüngliches Sigma und ursprünglicher Beobachtungs-Maximum-Floor bleiben gleich. Kein Flughafen-Gradabschlag und kein Parameterfit auf Gewinn/Verlust.

Für einen archivierten **ungesättigten** Anker ist die Gegenrechnung exakt identifizierbar:

```
bias = gewichtetes Mittel(raw_max − corrected_max)
candidate_anchor = clip(original_anchor + 0.8 × bias, −2, +2)
candidate_center = max(original_observed_max, original_pre_live_center + candidate_anchor)
```

Alle 30 Ausgangsfälle sind hierfür auswertbar. Wäre der originale Anker bereits bei ±2 °C gekappt, wäre sein ungekappter Rest nicht rekonstruierbar; der Code weist den Fall dann als nicht nachrechenbar aus. Er erfindet keinen Rest. Die zeitliche Modell-/METAR-Ausrichtung des Originals bleibt in diesem Kandidaten bewusst erhalten und bleibt ein eigener Forschungsbedarf.

### Wetterqualität auf derselben unveränderten Ausgangskohorte

| Kohorte | N | Alte / neue Modal-Treffer | Alter / neuer Center-MAE | Alter / neuer Multiclass-Brier |
|---|---:|---:|---:|---:|
| Alle ausgewählten HI-Forecast-Zeitpunkte | 30 | 5 / 16 | 0,925 / 0,585 °C | 0,7855 / 0,6367 |
| Amsterdam | 17 | 1 / 11 | 0,878 / 0,474 °C | 0,7619 / 0,5618 |
| Warschau | 10 | 4 / 4 | 0,751 / 0,685 °C | 0,7274 / 0,6962 |

Das sind **neue Modal-Buckets**, keine rückwirkend gewonnenen alten Papierpositionen. Die alten fünf Gewinne, Trades, Ask-Preise und deren P&L bleiben unverändert.

Die Wahrscheinlichkeit der **ursprünglich gekauften** Buckets sinkt im Kandidaten durchschnittlich von 45,38 % auf 37,90 %. Deren tatsächliche Trefferquote bleibt 16,67 %. Binärer Brier verbessert sich von 0,21221 auf 0,16518; die ausgewählte Wahrscheinlichkeit ist dennoch weiterhin deutlich überhöht. Eine vollständig belegte Preis-/Handels-Kalibrierung folgt daraus nicht.

### Entwicklung, Zeitvergleich und echte neue Tage

- Entwicklungsfenster: Zieltage vor 15.11. (hier 19 HI-Fälle). Multiclass-Brier 0,7417 → 0,6315; Center-MAE 0,813 → 0,606 °C.
- Retrospektiver Zeitvergleich 15.–28.11. (11 Fälle): Multiclass-Brier 0,8610 → 0,6457; Center-MAE 1,117 → 0,548 °C. **Diese Ergebnisse waren im vorliegenden Auftrag bereits sichtbar. Dieser Zeitvergleich ist kein unberührter Kandidaten-Holdout.** Es wird keine echte OOS-Freigabe daraus erklärt.
- Nach dieser Definition frühester neuer prospektiver Zieltag: **30.11.2026**. Mindestens 30 neue Flughafen-Tage je beantragtem Freigabebereich, nicht 30 mehrfach gezählte Checkpoint-Positionen.
- `scripts/record_opportunity_candidate.py` ist ein vorbereiteter, nicht eingeplanter Recorder. Er akzeptiert nur einen frischen kausalen Feed, tatsächliche aktuelle Ortsdaten und ein passendes Checkpoint-Fenster. Er speichert eigene Input-/Code-/Protokoll-Hashes und die reale Aufnahmezeit append-only. Er enthält weder Order-/Trade-Funktionen noch einen Scheduler.
- Zukünftige gepaarte Auswertung verlangt denselben Input-Hash wie der ursprüngliche Kontroll-Forecast. Späteres Berechnen aus alten Inputs allein wird ausdrücklich als **post-freeze replay**, nicht als live aufgezeichnete prospektive Prognose bezeichnet.
- Kontrollierter Review: gepaarter Multiclass-Brier, gewählter-Bucket-Brier/Log Loss, Center-MAE, Reliability und Aufnahmeabdeckung; Unsicherheit auf Flughafen-Tagen statt auf duplizierten Regeln berücksichtigen. Für einen Handelsnachweis zusätzlich zeitgenössische neue Bucket-Preise, Gebühren und ausführbare Tiefe vorsehen. Keine automatische Freigabe ist implementiert.

## 6. Änderungen im Draft und Validierung

1. Neues Modul für selektierte Kalibrierung, Flughafen-/HC-Vergleiche, Konzentration, Verlustserien und gesonderten Gebühren-/Ausführungsnachweis.
2. Konsistenter Funnel aus denselben deduplizierten Positionen wie Performance; alte Rohdatensätze bleiben erhalten.
3. High Interest heißt in der UI **„Berechneter Preisvorteil · unbestätigt“**. Historische Trefferquote und aktuelle Modellwahrscheinlichkeit bleiben getrennt.
4. Eigenständiger, getesteter Kandidat und Offline-Auditscript; keine Integration in den aktiven Forecast-/Selector-Pfad.
5. Vorbereiteter prospektiver Recorder ohne Workflow, Deployment oder automatische Ausführung.

Geprüft: **474 Python-Tests**, inklusive echter Streamlit-Ansicht mit dem eingefrorenen 30-Fälle-Journal; **19 Worker-Tests**. Ruff, Compile und alle 30 geschützten Baseline-Hashes bestehen. Weitere Tests sichern Deduplizierung, Ergebnisrevisionen, fehlende Wahrscheinlichkeiten, getrennte METAR-/Markt-Nenner, unveränderte Historie, Auswahl-Brier, Sättigungsgrenze und Verbot rückdatierter Kandidatenaufnahmen. Die zusätzliche Hashprüfung hält eingefrorenen Selector, Feed, Store, Regeln, Policy und Kalibrierungs-Seed bytegleich zum Ausgangsstand.

Reproduktion ohne Netzwerk oder Produktionsdatenbank:

```sh
python scripts/analyze_opportunity_scanner.py \
  --journal research/scanner_error_audit_v1/inputs/journal-2026-11-29.json.gz \
  --output research/scanner_error_audit_v1/results
pytest -q tests/test_opportunity_diagnostics.py
```

## Verbleibende Blocker und Entscheidung

| Bereich | Entscheidung | Verbleibender Nachweis |
|---|---|---|
| Amsterdam / bestehendes High Interest | Keine Handelsfreigabe | Selektierte Wahrscheinlichkeiten deutlich zu hoch, Modell-/Anker-Inkonsistenz und Zeitzuordnung |
| Anker-Kandidat | Getrennte prospektive Forschung vorbereiten | Keine unberührten Live-Tage; Intraday-Bias-Annahme und zeitlicher Anker noch zu validieren |
| Warschau / HC-A | Weiterer Forschungskandidat | Nur fünf Tage, Gewinnkonzentration und unbestätigte Kosten/Ausführung |
| Markt- und Settlement-Zuordnung | Kein systematischer +1-Bucket-Fehler gefunden | Zeitgenössische Vertrags-/Raw-METAR-Semantik und tatsächliche Eingangszeiten archivieren |
| Reporting-Korrektur | Technisch getestet, im Draft reviewbar | Kein Merge/Deployment in diesem Auftrag |
| Netto-Handelsvorteil | Nicht nachgewiesen | Neue, korrekt kalibrierte, zeitgerecht bepreiste und kosten-/tiefengeprüfte Fälle |

## Quellenlinks

- [Geprüfter Repository-Stand](https://github.com/Weatherman84/weatherman-madrid/tree/cf11b3d97f0f49c47c99f43905a0bb5c1b011483)
- [Journal-Artefakt / Actions-Run](https://github.com/Weatherman84/weatherman-madrid/actions/runs/46281308217)
- [Öffentliches Scanner-Journal – veränderlicher Stand](https://weatherman-opportunity-scanner-shadow.stefan-fleck.workers.dev/opportunity-scanner-journal.json)
- [Aktuelle Polymarket-Gebührendokumentation](https://docs.polymarket.com/trading/fees)
- [Offizielle Erläuterung gebührenpflichtiger Märkte](https://help.polymarket.com/en/articles/13364471-maker-rebates-program)
- Die 15 aktuellen Gamma-Event-Quellen und deren Abrufzeiten stehen einzeln in der Metadaten-Datei unter `inputs/`.
