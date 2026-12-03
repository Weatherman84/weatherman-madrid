# Madrid v11 – Aufnahmekorrektur und Champion-Nachvollziehbarkeit

Stand: 3. Dezember 2026. App 1.0.27. Auftrag: „dann behebe sie bitte“.

## Nachgewiesene Ursachen

Am 3. Dezember erreichte Run `47133009415` den Modellabruf erst um 15:59:30
Europe/Madrid. Die vorhandene Zeitprüfung lehnte ECMWF vor dem Abruf ab:
`insufficient_capture_time`. Der erfasste Fehlversuch ist keine Prognose.
Am 2. Dezember war der Quellenabruf mit `HTTPStatusError` gescheitert.

Ein separat durchgeführter öffentlicher Quellencheck am Abend des 3. Dezember
zeigte HTTP 307 bei den ursprünglichen ICON-Metadaten-URLs. Der alte Shadow-Client
folgte Weiterleitungen nicht. Das ist eine konkret reproduzierte Abrufschwäche;
der damalige HTTP-Fehler am 2. Dezember ist ohne archivierten Statuscode nicht
abschließend auf genau diese Weiterleitung zurückzuführen.

Der gleiche Abendcheck zeigte vollständige 24-Stunden-Kurven, aber Abweichungen
zwischen gelieferten `daily.temperature_2m_max` und dem Maximum der gelieferten
Stundenwerte: ECMWF 10,2 vs. 10,3 °C, ARPEGE 8,9 vs. 8,8 °C, UKMO 10,1 vs.
10,0 °C. Diese nachträgliche Diagnose ist **kein** historisch verfügbarer Forecast.
V2 verlangte im Feature-Adapter Gleichheit auf 1e-8 und fiel deshalb wiederholt
auf seine Referenz zurück. Die fünf alten Aufnahmen bleiben fünf Fallbacks;
es existiert zum Freigabezeitpunkt noch kein live bewiesener Kurvenfall.

## Aufnahmeversorgung

- Der vorhandene reguläre Collector-/Feed-Abschluss darf den Worker jetzt schon
  ab **15:35** starten. Zusätzliche GitHub-Zeittrigger decken diese frühen Minuten
  in Winter- und Sommerzeit ab. Der Runner wartet vor frühen Abrufen bis 15:45.
- Die sechs neuesten aktuellen Produkte werden parallel und mit begrenzten
  Timeouts abgerufen; normale Provider-Weiterleitungen werden verfolgt.
- Vor der Prognose wird bis **15:50** gewartet und die neueste Lauf-/Verfügbarkeits-
  Metadatenkennung aller Modelle erneut geprüft. Bei Änderung wird frisch neu
  abgerufen. Ein älterer passenderer Modelllauf wird niemals ausgewählt.
- Das Prognosefenster bleibt **15:50 <= Aufnahme < 16:00 Madrid**. Nach Cutoff
  gibt es keinen Forecast, Backfill oder nachträglich erfundenen OOS-Tag.
- Bei der DB-Aufnahme müssen die bereits separat empfangenen Modellkurven nicht
  erneut aus den produktiven Modelltabellen gelesen werden. Beobachtungen, TAF
  und bekannte Driver bleiben in einer Repeatable-Read-/Read-Only-Transaktion.
- Beim Deployment führt `audit` für Quelle V3 ausschließlich öffentliche
  Provider-Checks aus: null DB-Abfragen, null neue Entscheidungen. Der Bericht
  `source-health-latest.json` wird getrennt von Forecast-Evidenz gespeichert.

## Explizit neue Eingabedefinition

`live_open_meteo_hourly_max_day_v3` definiert das Modellmaximum als Maximum
**derselben vollständigen lokalen Stundenkurve**, aus der das Kurvenmerkmal
berechnet wird. Das originale Provider-Tagesmaximum bleibt im unbearbeiteten
Response und als benanntes Diagnosefeld erhalten. Es wird nicht heimlich dem
Stundenmaximum gleichgesetzt und die bisherige Gleichheitsprüfung nicht gelockert.

Die Quelle ist ab Zieltag **4. Dezember 2026** zulässig. Vertrag und Hash liegen
in `research/madrid_shadow_source_v3/PROTOCOL.json`. Alle Rohantworten, Metadaten
vor/nach Abruf, Empfangszeiten und die spätere Lauf-Revalidierung werden archiviert.
Die Eingaben und das Kurvenmerkmal müssen daraus exakt reproduzierbar sein.

Diese Änderung betrifft die Eingabedefinition des Research-Shadow. Der eingefrorene
Kandidat, seine Parameter und das Sechs-Modell-Set bleiben unverändert. V1/V2/V3
werden separat gezählt und ausgewertet; die alten Dateien werden nicht verändert.
Neue V3-Evidenz beginnt bei null, mindestens 30 echte neue sequenzielle Tage plus
Güteprüfungen bleiben erforderlich. Kein automatischer Aufstieg und keine Trades.

## Champion-Anzeige

Der öffentliche Export vom 3. Dezember, 21:17:02 Madrid, enthält für Late 16:00
10,2489 °C gewichtete Rohbasis, 10,9341 °C nach Bias, 10,7748 °C nach additiven
Live-Faktoren, 10,9846 °C nach Tages-Konditionierung und 11,1760 °C final. Modal
ist 11 °C; der finale Stored-METAR-Wert ist 10 °C. Dieser gespeicherte Stand
belegt die konkrete vom Nutzer zuvor gesehene aktuelle 12-°C-Anzeige nicht.

Die App stellt deshalb nun den **aktuellen** Center auf zwei Nachkommastellen,
den getrennten Modal-Bucket, den tatsächlichen Berechnungszeitpunkt und alle
Center-Übergänge bis zum Champion dar. Bei null Modellrestanstieg werden die
verbleibende obere Wahrscheinlichkeitsmasse und der Verteilungscharakter sichtbar.
Die Darstellung ist keine zusätzliche Modellprognose und ändert keinen Wert.

Ein konkreter Anzeige-Zeitfehler ist behoben: Bei einer behaltenen Sitzungsversion
wurde bisher die aktuelle UI-Zeit als Berechnungszeit angezeigt. Jetzt bleibt die
ursprüngliche Berechnungszeit erhalten; bei alten Sitzungseinträgen ohne Zeit wird
sie als unbekannt angezeigt. Andere Zieltage werden nicht übernommen.

## Grenzen der Erfolgsaussage

Bestandene Tests und ein öffentlicher Quellencheck beweisen noch keine gelungene
Aufnahme im nächsten Zeitfenster. Der erste echte V3-Kurvenfall, seine gespeicherte
Aufnahmezeit und unveränderte Quellmetadaten müssen nach dem nächsten Lauf geprüft
werden. Ein erfolgreicher Workflow allein reicht nicht aus.

Geschützte Forecast-Baseline v10.7.10, Champion-Gewichte, Biaswerte, TAF-Stufe,
Day-/Peak-Lock und Wettlogik bleiben byte-identisch. Es gibt keine nachträgliche
Temperaturabsenkung des produktiven Champions anhand dieses einzelnen Fehlertags.
