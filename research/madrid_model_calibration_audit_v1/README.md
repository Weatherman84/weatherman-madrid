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

## Künftige Erfassung und Grenzen dieses PR

`capture_calibration_rows` formatiert die tatsächlichen Werte aus `LiveNowcast.current` und den Trainingssample derselben Berechnung. Es prüft die Bias-Rekonstruktion, das Performance-Gewicht, die Korrekturgleichung und normierte Gewichte. Es gibt tatsächliche Trainingsfälle, Grenzen, Anzahl und Sample-Hash aus. Negative Biaswerte erhöhen die Temperatur: `korrigiert = roh − Bias`.

**Diese Produzentenfunktion ist noch nicht an den Collector angeschlossen.** Es gibt keinen aktivierten neuen Recorder und keine nachträglich erfundenen Aufnahmen. Das vorhandene Checkpoint-Speicherformat erhält den Trainingssample nicht vom geschützten Engine-Pfad. Für eine belastbare spätere Erfassung muss der tatsächliche Berechnungsaufruf seine Daten in einen separaten, zeitgestempelten Audit-Beleg übergeben. Eine spätere Neu-Berechnung darf nur als Neu-Berechnung bezeichnet werden. Auch übereinstimmende Parameter beweisen nicht die damalige Verfügbarkeit der Trainings-Actuals; hierfür braucht es versionierte Verfügbarkeitsbelege.

Der additive Daily-Export-Baustein benötigt keine weiteren Datenbankabfragen. Das Offline-Skript fragt keine Datenbank oder Provider ab. Geschützte Engine, Collector, Schema und produktive Parameter bleiben unverändert. Dieses Research-PR wird als Draft vorbereitet; keine Aktivierung durch dieses PR.

## Vergleich und Freigabeempfehlung

Der beigefügte Entwurf `comparison-protocol.json` priorisiert Modal-Treffer, Brier Score und Log Loss. MAE bleibt ergänzend. First/Late und die übrigen Checkpoints werden separat auf identischen Fällen bewertet. Trainingsfenster 30/60/90 Tage sind Entwicklungskandidaten, keine nachträglich für November eingefrorenen Gewinner. Die Novemberfälle wurden bereits untersucht und dürfen nicht als unberührter Test ausgewiesen werden.

Für den vollständigen Champion mit/ohne GFS müssen auch modellabhängige Gewichte, Ausreißer, Regime, Stundenkurven, METAR-/TAF-Anpassungen und die abschließende Verteilung neu berechnet werden. Ein Abzug aus dem fertigen Mittelwert reicht nicht. Zuerst muss der unveränderte vollständige Replay gegen den gespeicherten Champion samt finaler Verteilung reproduzierbar übereinstimmen. Fehlen Eingaben oder deren damalige Verfügbarkeit, ist der Fall für eine zertifizierte Auswertung gesperrt.

**Empfehlung: Export zur Datentransparenz freigeben, noch keine Bias- oder GFS-Änderung.** Zuerst Erfassung am tatsächlichen Berechnungsaufruf vervollständigen und vollständige Replay-Eingaben archivieren. Danach Entwicklungsvergleich, Freeze und mindestens 30 echte neue sequenzielle OOS-Tage mit bestehenden Güteprüfungen. Der bisherige Modellstufenvergleich ist kein Ersatz für diesen Nachweis.
