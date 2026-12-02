# Amsterdam-Aufzeichnung – Aktivierung am 2. Dezember 2026

Freigabe: Nutzerauftrag „ok bitte live gehen und aktivueren“.
Umfang: Anzeige aus PR #39 und getrennte, automatische EHAM-Forschungsaufzeichnung
aus PR #40. Keine Modell-Promotion und keine Trades.

## Betrieb

- Workflow **17 – Amsterdam paired anchor research capture** läuft auf dem
  Hauptbranch. Der bestehende Feed-Abschluss ist ein zusätzlicher Zeittrigger;
  ein Fünf-Minuten-Zeitplan zwischen 08 und 17 UTC dient als unabhängige Absicherung.
  Ein Abschlusslauf um 18:50 UTC aktualisiert verpasste Slots. GitHub-Verzögerungen
  werden ausgewiesen, nicht durch nachträgliche Prognosen verdeckt.
- Dauerhafte Rohdaten und Status liegen ausschließlich im separaten Branch
  **amsterdam-anchor-shadow-data**. Keine zusätzlichen Secrets, Datenbank oder
  Cloudflare-Bindung erforderlich. Der Workflow nutzt seinen eigenen, auf dieses
  Repository begrenzten GitHub-Token zum Anhängen der Daten.
- Die ersten vollständigen Aufnahmetage beginnen am **3. Dezember 2026**. Am
  späten Aktivierungsabend des 2. Dezember gibt es keinen zulässigen Forecast-Slot.
  Der Startlauf muss deshalb ARMED und null OOS-Prognosen melden.
- Pro Datum wird vor der Aufnahme ein unveränderlicher Plan der vier bestehenden
  Peak-Checkpoints aus ausschließlich bekannten Vortagsdaten gespeichert.
  Die Peak-Historie und ihre Eingangsdaten werden archiviert. Eine verspätete
  Planerstellung bleibt sichtbar. Auch komplett fehlende Tage zählen mit vier
  erwarteten Slots in der Abdeckungsdiagnose.
- Die bestehende Kontrolle und der eingefrorene Anker-Kandidat bleiben unverändert.
  Bereits der alte Recorder prüft vollständige Kurven und METAR-/Zeitprovenienz
  und speichert das Wetterpaar vor allen Markt-Abfragen.
- Scheduler-Erfolg zählt nicht als Aufnahme. Das Betriebsjournal verlangt eine
  tatsächlich versiegelte Datei und prüft deren Aufnahmezeit gegen das geplante
  Fenster. Die Rohdateien und Tagespläne werden beim Publizieren niemals ersetzt.
- Fehlgeschlagene Quellen werden nach Möglichkeit samt Fehlerstatus gespeichert;
  anschließend meldet der Workflow den Fehler. So wird ein roter Lauf nicht zum
  verschwundenen Versuch. Bei Runner-Abbruch kann eine Aufnahme fehlen; hierfür
  bleibt der Tagesplan der maßgebliche Nenner.

## Freigabestatus

`research_only=true`, `automatic_promotion=false`, `automatic_execution=false`.
Automatisch ist nur die Datenerhebung. Mindestumfang: 30 neue unterschiedliche
EHAM-Tage je Freigabeumfang plus bestandene Qualitätsprüfungen. Aufgezeichnete Tage
und tatsächlich mit späteren Outcomes ausgewertete OOS-Tage sind verschiedene
Zahlen. Der Startstatus behauptet keinen Handelsvorteil und keinen Fill.

Der bisherige Scanner, Warschau/HC-A, die Madrid-Engine und geschützte Baseline
werden durch die Aktivierung nicht methodisch verändert.
