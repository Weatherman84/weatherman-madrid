# Madrid: Auswahl des zusätzlichen Winter-Checkpoints

Stand 17.12.2026. **Empfehlung: 13:00 Europe/Madrid**, zusätzlich zu den bisherigen
Zeitpunkten. Dezember–Februar. Research only; automatische Promotion und Ausführung
bleiben aus.

## Ergebnis der Zeituntersuchung

190 vollständige meteorologische Wintertage aus Dezember 2024–Februar 2025,
Dezember 2025–Februar 2026 und 1.–16. Dezember 2026. Die erste Meldung des späteren
METAR-Tagesmaximums liegt im Median bei **15:00 Madrid**.

| Kandidat | Median Abstand bis zur ersten Meldung des späteren Maximums | Mindestens 90 min Vorlauf | Tagesmaximum bereits bekannt |
|---|---:|---:|---:|
| 12:00 | 180 min | 88,9 % | 3,2 % |
| 12:30 | 150 min | 83,2 % | 3,7 % |
| **13:00** | **120 min** | **72,1 %** | **6,3 %** |
| 13:30 | 90 min | 55,3 % | 11,1 % |
| 14:00 | 60 min | 42,6 % | 16,8 % |
| 14:30 | 30 min | 32,6 % | 27,9 % |
| 15:00 | 0 min | 18,9 % | 44,7 % |
| 16:00 | −60 min | 4,7 % | 67,4 % |

„Bereits bekannt“ benutzt nur Meldungen bis Uhrzeit minus fünf Minuten. Der Abstand
bezieht sich dagegen auf den tatsächlichen ersten Meldezeitpunkt. Meldung um 13:00
und Bekanntheit zum Informationsstichtag 13:00 sind deshalb verschieden.

13:00 bietet einen sachlich begründeten Kompromiss: gegenüber dem bestehenden
First Live um 12:00 eine weitere Stunde beobachteten Temperaturverlaufs, gegenüber
13:30 eine halbe Stunde mehr Vorlauf. Die durchschnittlich danach noch eintretende
Zusatzwärme beträgt 3,15 °C, gegenüber 4,58 °C um 12:00 und 2,32 °C um 13:30. Das
ist **kein Prognosefehler und keine nachgewiesene Unsicherheitsreduktion**. Eine
Trefferquote des Champion/v11 um 13:00 lässt sich aus dieser Tabelle nicht ableiten.

Im zusätzlichen November/Dezember-Vergleich 2026 stehen 45 vollständige Tage zur
Verfügung. Dort hat 13:00 ebenfalls median 120 Minuten und in 75,6 % der Fälle
mindestens 90 Minuten Vorlauf. Für Dezember 2026 allein (16 Tage) liegt der Median
bei 150 Minuten. Diese kleine jüngste Teilmenge war kein unabhängiger Holdout.

## Datenvertrag und Grenzen

- Quelle: IEM-Archiv der tatsächlich gemeldeten LEMD-METAR-Temperaturen, Produkte
  Routine-METAR und SPECI, ganzzahlige Celsius-Werte. Die Daten wurden am 17.12.2026
  abgerufen. Keine AEMET- oder Reanalyse-Temperaturen.
- Gemeinsame volle Madrider Kalendertage; alle 48 erwarteten halbstündlichen
  Routine-Zeitpunkte müssen vorhanden sein. Ergänzende SPECI bleiben enthalten.
  Widersprüchliche gleichzeitige Temperaturen und unvollständige Tage sind ausgeschlossen.
- Insgesamt 286 Tage in den drei November–Februar-Fenstern, davon 277 vollständig;
  190 davon Dezember–Februar. Alle neun Ausschlüsse sind im JSON genannt.
- Letzter abgeschlossener Auswertungstag: **16.12.2026**. Der noch laufende 17.12.
  wurde nicht als vollständiger Archivtag behandelt.
- Historische Empfangszeiten sind unbekannt. Die Fünf-Minuten-Verfügbarkeit ist
  eine explizite Annahme für diese Zeitdiagnose. Es werden keine historischen
  13-Uhr-Prognosen konstruiert und keine neuen Forecast-OOS-Tage behauptet.
- Auf allen **12 überlappenden abgeschlossenen Tagen** stimmen IEM-Tagesmaximum
  und finales Stored-METAR-Maximum der vorhandenen Exporte überein. Das zertifiziert
  die historische IEM-Reihe außerhalb dieser Überlappung nicht als Produktionsarchiv.
- Die Tabelle beschreibt Beobachtungszeitpunkte. Sie beweist weder, dass ein Markt
  danach erst auf 99 % geht, noch einen besseren Brier/Log Loss oder positiven Edge.

## Marktzeiten

Auf 11., 14. und 16.12. wurde die öffentliche Preishistorie für den später richtigen
Bucket angefragt. Gamma lieferte die Event-/Token-Zuordnung; der bisherige
CLOB-History-Endpunkt antwortete mit HTTP 410, der dokumentierte Data-API-v2-Weg
mit HTTP 403. Es liegen daraus **keine verwertbaren historischen Preisreihen** vor.
Aktuelle Abrechnungspreise aus Gamma wurden nicht als frühere Marktpreise verwendet.

13:00 ist deshalb eine **meteorologisch begründete Arbeitswahl**, kein bewiesenes
Preis-/Prognoseoptimum. Die neue Aufnahme speichert parallel den tatsächlichen
Marktstand mit Empfangszeit, YES-Preis, Bid/Ask und Closed-Flag, soweit geliefert.
Gamma-Angaben bleiben indikativ; Ausführbarkeit und historische Orderbuch-Tiefe
werden nicht unterstellt. Fehlende Marktpreise bleiben sichtbar und verhindern
keine rechtzeitige meteorologische Prognoseaufzeichnung.

## Konkrete Umsetzung

Die App bekommt im Winter eine zusätzliche Zeile **Winter Live @13:00**, zwischen
First und Late Live, sowie eine eigene Spalte für ihre gespeicherten Bucket-Massen.
Sie zeigt Modal, Runner-up, Center, Informations-/METAR-/Speicherzeit und eine
aufklappbare Aufnahme-/Auswertungshistorie. Eine fehlende Prognose bleibt leer.
Die frühere Uhrzeit ersetzt keine bestehenden historischen Zeitreihen.

Ein eigenständiger Job berechnet den **unveränderten kanonischen App-Champion** auf
einem tatsächlich gelesenen, verifiziert schreibgeschützten Datenbanksnapshot.
Die erste gültige Aufnahme im Fenster 12:50 bis strikt vor 13:00 gewinnt. Die
konkrete Eingabezeit wird angezeigt; das Ergebnis wird nicht rückwirkend als exakt
um 13:00 berechnet etikettiert. Eingaben, Wahrscheinlichkeiten und Quellenhashes
werden vor dem Deadline-Check vollständig geschrieben und fsync-gesichert.

Der Winter-Job speichert ausschließlich im zusätzlichen Unterpfad
`winter-checkpoint/` des vorhandenen getrennten Daten-Branches
`madrid-v11-shadow-data`. Er schreibt keine Forschungsdaten in die Produktions-DB.
Er verwendet denselben Publikations-Lock wie v11 und verändert dessen Dateien nicht.
Vorhandene Objekte und Forecasts können nicht überschrieben werden. Verspätete
Berechnungen/Speicherungen zählen nicht als OOS; verpasste Tage bleiben als Lücke
sichtbar. Audits erzeugen keine Aktivierung und keine Prognose.

Die bestehende Quellen-Vorbereitung erhält im Winter den zusätzlichen Zeitraum
12:20–12:50; der vorhandene Collector liefert dafür den :37-Takt. Das verwendet
seinen bestehenden Quellschreiber. Modellparameter, Gewichte, Bias und Forecast-
Implementierung bleiben unverändert. **Alle 30 geschützten Baseline-Dateien bleiben
bytegleich**, einschließlich der ursprünglichen vier Checkpoints und ihrer vier
Meteoblue-Kontingente. Der neue Zeitpunkt führt kein fünftes Meteoblue-Fenster ein.

Ab 06:00 Madrid am Folgetag erfolgt die Bewertung gegen Stored-METAR-Maximum:
Modal, Top-2, Brier und Log Loss; Vergleich mit „bekanntes Maximum bleibt bestehen“
auf demselben frühen Informationsstand. Null Wahrscheinlichkeit bedeutet unendlichen
Log Loss, ausdrücklich markiert. Fehlende Outcomes bleiben offen. Mindestens
30 echte sequenzielle OOS-Tage plus erfüllte Güte-/Provenienzanforderungen bleiben
Voraussetzung für eine spätere Promotion; es gibt keine automatische Freigabe.

**v11 wird nicht als frühe Prognose ausgegeben.** Seine eingefrorene Variante ist
für 16:00 trainiert und verlangt diesen Zeitpunkt im Eingabevertrag. Die neue
13-Uhr-Aufzeichnung bewahrt reproduzierbare Eingaben für eine separat zu prüfende
frühere Variante. Ein bloßes Vorziehen oder Umetikettieren der 16-Uhr-Ergebnisse
ist kein gültiger früher Methodenvergleich.

## Quellen und Reproduktion

IEM-Download: https://mesonet.agron.iastate.edu/request/download.phtml?network=ES__ASOS

CSV-API: `https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py` mit
`station=LEMD`, `data=tmpc`, `tz=Etc/UTC`, `format=onlycomma`,
`report_type=3&report_type=4`. Abruffenster 31.10.2024–02.03.2025,
31.10.2025–02.03.2026, 01.11.2026–18.12.2026. `sources.json` nennt die exakten URLs,
Bytegrößen und SHA-256-Werte.

Produktionsabgleich: öffentlicher Pages-Export mit Stand 09.12.2026 und tatsächliches
Actions-Artefakt **17160690145**, Run **50147788762**, erzeugt am 17.12.2026 um
20:16:48 UTC. Das aktuelle JSON hat 14.695.317 Bytes und SHA-256
`def2fae05d358c9c718fd4661bff6fbdbdc2d891e05e7b1cdff837df48e3d77e`;
Größe und Hash stimmen mit seiner Publikationsmetadatei überein. Die veralteten
öffentlichen Latest-Dateien werden nicht als aktueller Export behandelt.

```bash
python scripts/analyze_madrid_winter_checkpoint.py \
  --iem iem-2024.csv --iem iem-2025.csv --iem iem_probe.csv \
  --export pages_latest.json --export current-daily-analysis-latest.json \
  --last-day 2026-12-16 \
  --output research/madrid_winter_checkpoint_v1/observation-timing.json
```

Das Ergebnis enthält sämtliche zugelassenen Tagesfälle und die vollständige Tabelle
aller acht geprüften Uhrzeiten. Die Prognose-/Aufnahmetests verwenden ausschließlich
synthetische Uhren; sie sind keine veröffentlichten Wetter- oder OOS-Prognosen.

## v11 Early 13 – Transfer (ab 19. Dezember 2026)

Der Winter-Recorder ergänzt eine **eigene** v11-Shadow-Reihe
`madrid_v11_early13_transfer_v1`. Der Kandidat und seine Reference werden zusammen
mit dem frühen Champion vor 13:00 Madrid in demselben unveränderlichen Objekt
festgeschrieben. Ein identischer tatsächlicher `input_as_of`, identische bereinigte
METARs, bekanntes Maximum und letzte Beobachtung sind zwingend. Alle drei sowie
die Persistenzkontrolle werden erst nach Tagesabschluss gegen Stored METAR bewertet.
Die bisherigen 16-Uhr-Dateien, Parameter und Ergebnisse bleiben unverändert.

Die eingefrorenen v11-Klassifikatoren, Prior-Verteilung, Tail und Backoff werden
unverändert übertragen. **Dies ist keine für 13 Uhr neu trainierte oder bereits
validierte Kalibrierung.** Das Kurvenmerkmal beschreibt nun die nach dem tatsächlichen
frühen Informationsstand verbleibende Erwärmung; Beobachtungs- und TAF-Alter verwenden
auch diesen Stand. `local_hour` enthält die echte Uhrzeit (der eingefrorene Koeffizient
war beim Training konstant 16 und hat Gewicht null). Die neue Kennung und der
Protokollhash trennen diese Übertragung von der 16-Uhr-Kohorte.

- **Reference:** v11 ohne das zusätzliche Kurvenmerkmal.
- **Curve:** Kandidat mit vollständiger vergleichbarer Restkurve.
- **Fallback:** exakt Reference, falls das Kurvenmerkmal nicht verfügbar ist und
  die übrigen Quellen gültig sind. Beim strikten vollständigen v3-Stundenprodukt
  ist eine gültige Curve der erwartete Pfad.
- **Nicht verfügbar:** fehlende, verspätete, widersprüchliche oder veraltete
  Modellquellen erzeugen keinen erfundenen Fallback und keine nachträgliche Aufnahme.
  Der frühe Champion kann unabhängig davon aufgenommen werden.

Für v11 werden sechs aktuelle Open-Meteo-Produkte mit vollständigem lokalen
Stundentag verwendet; Tagesmaximum und Kurve stammen je Modell aus demselben Payload.
Die aktuelle Laufmetadaten werden um den Abruf und nochmals vor der Aufnahme geprüft.
Alle Empfangs- und Prüfzeitpunkte müssen vor dem gemeinsamen Informationsstand und
vor 13 Uhr liegen. Die Modelleingänge des Champions können abweichen; gleich ist der
METAR-Informationsstand, nicht zwingend das gesamte Modellensemble. Der zusätzliche
Abruf erfolgt nur bei einer noch offenen realen Aufnahme, vor dem DB-Snapshot.
Audit, geschlossene Lücken und bereits gespeicherte Tage lösen keinen Abruf aus.

Das Objekt archiviert vollständige Quellen und Merkmale, Input-/Code-/Parameter-/
Protokollhash sowie beide Vektoren, Modal und Runner-up. Das kompakte öffentliche
Journal enthält die überprüfbaren Merkmale und Wahrscheinlichkeiten. App-Spalten
Reference/Curve/Fallback erscheinen ausschließlich in der Winter-13-Uhr-Zeile;
die alten 16-Uhr-Spalten und deren Historie bleiben getrennt.

Die Auswertung berichtet Modal, Top-2, Brier und Log Loss für v11, Reference,
Champion und Persistenz **auf denselben erfolgreich aufgenommenen Tagen**. Curve
und Fallback werden zusätzlich getrennt ausgewiesen. Aufnahmeausfälle und längste
wirklich sequenzielle OOS-Reihe werden sichtbar; alte 16-Uhr-Ergebnisse oder
retrospektive Nachrechnungen zählen nicht mit. Unendlicher Log Loss der Punktkontrolle
wird explizit angezeigt, nicht durch ein willkürliches Epsilon beschönigt.

`research_only=true`, `automatic_promotion=false`, `automatic_execution=false`.
Mindestens 30 echte sequenzielle OOS-Tage plus bestandene Güte- und Provenienzkriterien
bleiben Voraussetzung für jede separat zu genehmigende Promotion. Der neue Job trifft
keine Handelsentscheidung und schreibt nicht in die Produktionsdatenbank.
