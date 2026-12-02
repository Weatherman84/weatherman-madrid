# Amsterdam – Vorbereitung des prospektiven Paarvergleichs

Stand: 1. Dezember 2026. **Vorbereitet, nicht aktiviert. Keine Freigabe.**

Dieser Forschungs-Draft baut auf dem getrennten Anzeige-Draft auf. Der bisherige
Draft #38 bleibt mit seiner ursprünglichen Historie und Evidenz nachvollziehbar.
Der Ordner `research/scanner_error_audit_v1` ist unverändert übernommen; sein
Bericht, die 30 Originalfälle und eingefrorenen Parameter behalten ihre Bedeutung.

## Was tatsächlich verglichen wird

- EHAM allein, alle vier bestehenden Peak-Checkpoints und alle qualitätsgültigen
  Aufnahmen, unabhängig von späterer Trefferquote oder High-Interest-Einstufung.
- Kontrolle: unveränderter Forecast-Produzent, neu auf exakt denselben archivierten
  Wettereingaben berechnet. Das ist eine **separate Forschungskontrolle**, keine
  behauptete Identität mit einer Aufnahme im aktiven Scanner-Journal. Die benutzte
  Peak-Historie, Seeds, Quelldaten, Zeiten und Code-Hashes liegen jeder Aufnahme bei.
- Kandidat: unverändertes `bias_consistent_anchor_research_v1` mit Protokollhash
  `475394a9ca42f8730ec82b8a3e799a5b0fc360fba0f41752ca12fc1e1a84c2ce`.
  Kein nachträglich gefitteter Temperaturabschlag, keine Änderung der Regeln,
  Gewichte, Streuung oder bisherigen Ergebnisse.
- Modelltemperatur zur METAR-Uhrzeit wird zusätzlich aus den Stundenwerten
  interpoliert und vor/nach bestehender Bias-Korrektur archiviert. Dies ist eine
  **Diagnose**, kein weiterer Prognosekandidat. Eine neue Methode zur zeitlichen
  Ausrichtung erfordert eine neue Version und eine eigene Evidenzreihe.

## Aufnahme und Qualitätsgrenzen

1. Reale aktuelle Uhrzeit; die CLI akzeptiert weder `--as-of` noch ein Zieldatum.
   Frühestes zulässiges Datum dieser neuen Aufzeichnungsdefinition: **2. Dezember
   2026**. Der tatsächliche Evidenzstart ist die erste gültige reale Aufnahme nach
   gesonderter Aktivierung. Seit dem 30. November werden keine Fälle nacherfunden.
2. Vollständiger lokaler Tag für alle drei gemeinsamen Modelle mit originaler
   24h-Vorlaufdefinition je gültiger Stunde; keine Auswahl eines bequemeren Runs.
   Zeitzonen, doppelte/fehlende Stunden, Modellidentität, endliche Temperaturen,
   Ausgabe- und Abrufzeiten werden geprüft. Sommerzeit-Tage haben 23/25 Stunden.
3. EHAM-Roh-METARs einschließlich vorhandener T-Gruppen bleiben erhalten. Beobachtung
   darf nicht nach dem Cutoff liegen und höchstens 90 Minuten alt sein. Die spätere
   Settlement-Auswertung muss Routine-METAR/SPECI, T-Gruppe und Rundung separat
   prüfen; der Recorder behauptet noch keine vollständige Settlement-Replikation.
4. Beide Prognosen werden **vor jeder Markt-Abfrage** unveränderlich gespeichert.
   Erste wettergültige Aufnahme pro Flughafen/Datum/Checkpoint/Protokoll gewinnt,
   unabhängig von anschließend verfügbaren Preisen. Versuche und Fehler werden
   separat protokolliert. Keine Wiederholung darf eine frühere Prognose ersetzen.
5. Danach werden Gamma-Ereignis, alle verfügbaren Bucket-Token, Gebührenantworten
   je Token und rohe Orderbücher mit Preis **und Menge** abgerufen. Gebührenabrufe
   liegen vor der Orderbuchabfrage. Anfrage-, Empfangs- und externe Buchzeiten
   bleiben getrennt. Keine erfundene Ersatzzeit bei fehlendem Buchzeitstempel.
6. Buch höchstens 60 Sekunden alt; Empfang höchstens 120 Sekunden nach versiegelter
   Prognose. Veraltete, zukünftige, gekreuzte oder unvollständige Bücher sowie
   unbekannte Gebühren/Station/Marktöffnung bleiben ausdrücklich markiert. Fehlende
   Preisdaten löschen keinen meteorologisch gültigen Paarvergleich.
7. Tiefe für einen hypothetischen Dollar, verfügbare Anteile und Mindestordergröße
   sind getrennte Größen. Genügend Notional bedeutet nicht automatisch, dass die
   Mindestordergröße erreicht wird. Weder Tiefe noch Gebührenantwort bestätigen
   einen Fill oder eine vollständige Gebührenformel; Netto-P&L bleibt unbekannt.

Die Marktquelle ist das öffentliche Gamma-Ereignis. `/books` ist ein öffentlicher
Lese-Endpunkt trotz HTTP POST; es gibt keinen Order-/Wallet-/Schlüsselzugriff.
Die Token-Gebührenquelle ist [GET /fee-rate](https://docs.polymarket.com/api-reference/market-data/get-fee-rate).
Es wird kein pauschaler historischer Gebührensatz unterstellt.

## Bedienung nach ausdrücklicher Aktivierung

Der Draft fügt **keinen Scheduler, Workflow, Deployment oder laufenden Prozess**
hinzu. Folgende Befehle sind eine Anleitung, im Auftrag nicht ausgeführt:

```bash
python -m pip install -e '.[dev]'
python -m scripts.capture_amsterdam_candidate --store /path/to/append-only-eham-records
python -m scripts.summarize_amsterdam_capture --store /path/to/append-only-eham-records
```

Optional `--peak-feed /path/to/current-outcome-free-feed.json` übernimmt ausschließlich
Peak-Historie abgeschlossener Vortage aus einem nicht zukünftigen Feed. Ohne Datei
werden eingefrorener Seed und bis zum Cutoff verfügbare abgeschlossene METAR-Tage
benutzt. Die konkrete Historie wird archiviert. Keine Production-DB-Abfrage.

`predictions/` enthält versiegelte Wetterpaare, `markets/` daran per Hash gekoppelte
Marktdaten, `attempts/` auch Fehler und Duplikate. Bei Abbruch zwischen Wetter- und
Marktspeicherung bleibt das Wetterpaar erhalten; fehlende Marktdaten werden sichtbar
gezählt. Alle Dateien tragen Inhalts-Hashes. Code und Definition werden vor jeder
Aufnahme gegen das eingefrorene Manifest geprüft; bei Abweichung wird abgebrochen.
Der alte kompakte Feed-Recorder bleibt für Reproduzierbarkeit unverändert, ersetzt
diesen Rohdatenpfad jedoch nicht.

## Auswertung und nächste Freigabeentscheidung

Mindestens **30 neue unterschiedliche EHAM-Tage** pro Freigabeumfang. Zwei oder vier
Checkpoints desselben Tages erzeugen keinen zweiten unabhängigen Tag. Alle geplanten
Slots ab tatsächlicher Aktivierung müssen in einem Aktivierungsplan feststehen;
Workflow-Erfolg oder nur vorhandene Dateien ersetzen diesen Nenner nicht. Das
Inventarskript zeigt deshalb geplante Abdeckung als unbekannt, bis dieser Plan
vorliegt, und zählt ohne separat geprüfte Outcomes **null ausgewertete OOS-Tage**.

Vor einer Modellfreigabe:

- Gemeinsame, zeitgerechte Paare nach Checkpoint bewerten: MAE, Bias, Modal-/Top-2,
  Multiclass-Brier, Log Loss, Reliability und Intervallabdeckung; Fehler und
  ausgeschlossene Aufnahmen vollständig begründen. Abhängigkeit innerhalb eines
  Tages berücksichtigen, Unsicherheitsintervalle auf Tagesebene berechnen.
- Bei der ausgewählten High-Interest-Kohorte zusätzlich ursprüngliche Auswahl und
  unveränderte Regeln aus den archivierten Eingaben nachvollziehen. Gesamtgenauigkeit
  darf deren eigene Kalibrierung nicht ersetzen. Eine neue Kandidaten-Auswahl ist
  eine eigene Strategie und erhält einen eigenen Nenner.
- Preise geänderter Buckets, markt-/datumsbezogene vollständige Kostenformel,
  Ordergröße, Tiefe und Slippage prüfen; Ergebnis ohne größten Gewinner und
  Verlustserien mitberichten. Keine P&L-Erfindung für nicht archivierte Preise.
- Entscheidung getrennt für Anzeige, Datenerhebung, meteorologisches Modell und
  Handel treffen. Kein automatischer Aufstieg bei Erreichen von Tag 30.
- Warschau/HC-A bleibt unveränderte Beobachtung des bestehenden Scanners; die neue
  EHAM-Aufzeichnung erweitert den Forschungsumfang nicht auf Warschau und erteilt
  diesem Kandidaten keine Freigabe.

Noch offen: Aktivierung und dauerhafte Ablage/Scheduling, lückenloser Slot-Plan,
neue reale Paare samt Outcomes, Vertragssemantik und belastbare Handelskalibrierung.
Empfehlung bleibt **NO RELEASE**. Vorbereitung ist keine Aktivierung und kein Deployment.
