# Madrid: Modell-/Checkpoint-Export und Bias-/GFS-Vergleich

Stand 7. Dezember 2026. Nur Research; keine Promotion, Ausführung oder Produktionsänderung.

## Ergebnis

Für 7. November bis 6. Dezember stehen 116 gespeicherte Checkpoints mit 1.044 Modellzeilen zur Verfügung. 113 Checkpoints sind `scheduled-causal`, drei `reconstructed-causal`; vier Morning-Aufnahmen fehlen (17./18./19./27. November). Fehlende oder rekonstruierte Fälle werden nicht als neue OOS-Forecasts gezählt.

823 Rohprognosen lassen sich anhand von Zieltag, Modell, Quelle, physischem Modelllauf, Verfügbarkeits- und Abrufzeitpunkt eindeutig dem gespeicherten Quellenbeleg zuordnen. Davon gehören 632 zu den 840 als verwendet ausgewiesenen Modellzeilen. Weitere 221 Quellenbelege fehlen im zusammengeführten Rohdatenexport. Es wird kein neuerer Abruf desselben Modelllaufs eingesetzt.

**Angewandter Bias, korrigierte Einzelmodellprognose, tatsächliches Gewicht und tatsächlicher Trainingszeitraum wurden historisch nicht je Modell gespeichert. Diese Felder bleiben `null`, im CSV leer.** Insbesondere werden die experimentellen Biaswerte aus der vorausgegangenen 41-Tage-Analyse nicht als Produktionsparameter übernommen. Auch aus aggregierten Ensemble-Centern wird keine Einzelmodellkalibrierung rückgerechnet.

Die aus dem Code bekannte Trainingsregel wird separat ausgewiesen: D−1-Auswahl vor 20:00 Madrid, Zieltag−90 einschließlich bis Zieltag ausschließlich, stationsbevorzugte Ground Truth, Bias-Schrumpfung n/(n+12). Das ist kein Beleg für die tatsächlichen Start-/Enddaten oder Anzahl der damaligen Trainingsfälle. Regime können den historischen Bias zusätzlich verändern. Performance-Gewicht, Ausreißermultiplikator, Regime-Gewichtung und finales normiertes Gewicht sind verschiedene Größen.

## Daten und Reproduktion

Die fünf öffentlichen Daily-Exporte vom 12./18./24./30. November und 6. Dezember sind die einzigen Datenquellen. SHA-256, Größe und `generated_at` werden im erzeugten Audit gespeichert. Der letzte Export wurde am 7. Dezember um 01:57:55 UTC erzeugt. Der Datensatz ist daher kein aktueller Live-Stand vom Nachmittag des 7. Dezember.

```bash
PYTHONPATH=src python scripts/export_model_checkpoint_audit.py \
  INPUT/2026-11-12.json INPUT/2026-11-18.json INPUT/2026-11-24.json \
  INPUT/2026-11-30.json INPUT/2026-12-06.json \
  --start 2026-11-07 --end 2026-12-06 --output OUTPUT
```

Ausgabe: `model-checkpoint-audit.csv`, gleichnamiges JSON mit Lückenbericht und Manifest sowie `stored-champion-checkpoints.json` mit vollständigen gespeicherten Champion-Verteilungen, Transformationskette und getrennten finalen Stored-METAR-Actual-Belegen. Widersprüchliche Checkpoints werden gesondert ausgewiesen, nicht durch „latest wins“ überschrieben. Unterschiedliche finale Actual-Belege bleiben sichtbar und müssen vor Scoring auf Eindeutigkeit geprüft werden.

Ein passender Abrufbeleg belegt die Rohdatenzuordnung, nicht die zeitgerechte Entscheidung. `fetched_at`, `available_at`, fachlicher Stichtag und `recorded_at` bleiben getrennt. 713 Modellbelege liegen nach dem exportierten `recorded_at`; dieser Zeitstempel allein zertifiziert daher keine tatsächliche Speicherabschlusszeit. Die Zuordnung wird nicht wegen dieses Befunds verworfen, aber auch nicht automatisch als punktgenau verfügbar zertifiziert.

## Anschluss an die tatsächliche Berechnung

Der Collector-Einstieg `scripts/run_madrid_collector_checked.py` ruft nun `ModelCalibrationCapture` rund um den vorhandenen Collector auf. Ein auf die geschützten Quell-Hashes begrenzter Return-Observer liest den tatsächlichen `calibration_scored`-Sample und das resultierende `LiveNowcast.current`. Er ersetzt keine Engine-Funktion und startet keine zweite Berechnung. Die Erfassung ist auf die vier festen Madrid-Checkpoints begrenzt; interne Challenger und rekonstruierte Aufnahmen werden ausgeschlossen. Ein vorhandener Debugger/Tracer oder eine unbekannte Engine-Version deaktiviert die Erfassung mit sichtbarem Diagnosefehler, während die vorhandene Forecast-Berechnung weiterläuft.

Die Kalibrierung wird gegen den Sample und die Gewichtszerlegung geprüft. Das Modellgewicht enthält Performance-Gewicht, Ausreißermultiplikator und Regime-Gewichtung; der angewandte Bias kann vom historischen geschrumpften Bias abweichen. Negative Biaswerte erhöhen die korrigierte Temperatur: `korrigiert = roh − Bias`.

Ein Beleg wird erst nach bestätigtem Root-Commit der bestehenden Forecast-Transaktion als gespeichert ausgegeben. Ein erfolgreicher Savepoint reicht nicht. Root-Rollbacks, zurückgerollte übergeordnete Savepoints und nicht abgeschlossene Transaktionen erzeugen keine bestätigte Aufnahme. Auch Fehler im Observer dürfen die Forecast-Werte oder die bestehende Speicherung nicht verändern; die Diagnose wird anschließend im Workflow sichtbar gemacht.

### Aufbewahrung und Export

- Der vorhandene Collector-Workflow erhält `madrid-model-calibration-audit.json` und komprimierte `madrid-model-calibration-replays/*.json.gz` als Artefakt mit 90 Tagen Aufbewahrung. Die Replay-Dateien enthalten die tatsächlichen vollständigen Eingaben des kanonischen Aufrufs einschließlich Stundenkurven, METAR, TAF, früherem Terminalzustand, historischen Snapshots/Varianten und relevanter Laufzeiteinstellungen. Spaltentypen einschließlich echter Datumsobjekte bleiben rekonstruierbar; ein bloßer JSON-String für Trainingsdaten würde den ursprünglichen Join nicht reproduzieren.
- Ein separater, nach dem Collector-Abschluss ausgelöster Publish-Workflow hängt bestätigte Belege unveränderlich an `madrid-model-calibration-data/receipts/<sha>.json` an. Nur dessen Publish-Job erhält Schreibrechte für Git-Inhalte; der Collector behält reine Leserechte für Git. Der Publisher prüft Quell-Workflow, Hauptbranch, Run-ID, Repository und Commit; er schreibt weder in `main` noch in die Datenbank. Die Publikation ist serialisiert. Es gibt keine rückwirkend erzeugten Aufnahmen.
- Das begrenzte öffentliche `journal.json` enthält die letzten höchstens 128 Belege. Identische Trainingssamples werden nach SHA-256 dedupliziert. Historische Belegdateien bleiben auf dem Datenbranch erhalten; die großen vollständigen Replay-Dateien liegen im zugehörigen Workflow-Artefakt, verknüpft durch Run-ID und SHA-256.
- Der Daily-Export liest das Journal erst nach Schließen seiner vorhandenen schreibgeschützten Datenbanktransaktion. Er begrenzt es auf seine Checkpoints. Die Übernahme verlangt passenden Stichtag, tatsächlichen Modellset, die gespeicherte Transformationskette, Spread und die komplette finale Champion-Verteilung. Bei fehlenden, abweichenden oder mehrdeutigen Belegen bleiben die Felder leer.
- Das Offline-CSV/JSON-Skript übernimmt die validierten Aufzeichnungen aus diesen Daily-Exporten. Trainingssamples sind über ihren Hash im JSON enthalten. Es nutzt keine Datenbank oder Provider.

Die bestehenden 30 geschützten Dateien, Forecast-Parameter und Datenbankschemata bleiben bytegleich. Die Anbindung benötigt keine zusätzlichen SQL-Abfragen. Neue Belege sind Beobachtbarkeitsdaten und werden nicht als zusätzliche Forecasts, Challenger oder OOS-Tage gezählt. Gleiche Parameter beweisen noch nicht die damalige Verfügbarkeit historischer Trainings-Actuals. Der entsprechende Zertifizierungsstatus bleibt deshalb ausdrücklich `false`.

### Nachweise und Live-Status

Die Integrationstests prüfen den echten kanonischen Berechnungspfad mit/ohne Observer, unveränderte Mittelwerte und Wahrscheinlichkeiten, erfolgreiche Root-Commits, Rollbacks einschließlich äußerer Savepoints, wiederholte Commits, Fehlerisolation, den Collector-Einstieg, Journal-Publikation und Daily-Export-Zuordnung. Vollständige Replay-Roundtrips werden sowohl mit Trainingskalibrierung als auch mit Live-METAR, Stundenkurven und bestehendem Terminal-Lock geprüft.

Diese Tests verwenden isolierte SQLite-Testdaten und sind keine Live- oder OOS-Aufnahmen. Der Codeanschluss ist implementiert. **Der Live-Rollout und der erste echte neue Checkpoint müssen nach Merge dieses Draft-PR gesondert nachgewiesen werden.** Ein PR oder grüner Workflow allein belegt noch keine gespeicherte Aufnahme.

## Vergleich und Freigabeempfehlung

Der beigefügte Entwurf `comparison-protocol.json` priorisiert Modal-Treffer, Brier Score und Log Loss. MAE bleibt ergänzend. First/Late und die übrigen Checkpoints werden separat auf identischen Fällen bewertet. Trainingsfenster 30/60/90 Tage sind Entwicklungskandidaten, keine nachträglich für November eingefrorenen Gewinner. Die Novemberfälle wurden bereits untersucht und dürfen nicht als unberührter Test ausgewiesen werden.

Für den vollständigen Champion mit/ohne GFS müssen auch modellabhängige Gewichte, Ausreißer, Regime, Stundenkurven, METAR-/TAF-Anpassungen und die abschließende Verteilung neu berechnet werden. Ein Abzug aus dem fertigen Mittelwert reicht nicht. Zuerst muss der unveränderte vollständige Replay gegen den gespeicherten Champion samt finaler Verteilung reproduzierbar übereinstimmen. Fehlen Eingaben oder deren damalige Verfügbarkeit, ist der Fall für eine zertifizierte Auswertung gesperrt.

**Empfehlung: Export zur Datentransparenz freigeben, noch keine Bias- oder GFS-Änderung.** Nach Live-Rollout zuerst einen tatsächlich gespeicherten Beleg samt Kalibrierung, Trainingssample und Replay-Archiv prüfen. Danach Entwicklungsvergleich, Freeze und mindestens 30 echte neue sequenzielle OOS-Tage mit bestehenden Güteprüfungen. Der bisherige Modellstufenvergleich ist kein Ersatz für diesen Nachweis.
