# KSS-App – Kühlschmierstoff-Dokumentation

Web-App zur Überwachung und Dokumentation wassergemischter Kühlschmierstoffe (KSS) an CNC-Maschinen:
wöchentliche Messung von Konzentration, pH, Nitrit und Sichtprüfung nach TRGS 611 / DGUV Regel 109-003,
Maßnahmen bei Abweichungen, Messmittel, Unterweisungen, Jahresberichte als Excel/PDF und Nachweise im Sinne
von ISO 9001. Läuft im Browser und lässt sich auf Handy und PC als App installieren (PWA).

**Funktionen im Überblick**

- Messungen mit errechneter Konzentration (Refraktometerwert × Faktor), Ampel nach Sollwerten je KSS,
  Nitrit- und pH-Grenzwerten, Sichtprüfung als Checkliste, Zusätzen und Messmitteln
- Wöchentlicher Routine-Rundgang über alle Maschinen mit Auswertung per Mail
- Maßnahmen bei Abweichung mit automatischer Wirksamkeitsprüfung, Stornieren statt Löschen, Änderungsprotokoll
- Prüfstatus (überfällige Maschinen, Messmittel, Unterweisungen) und wöchentliche Erinnerungsmail
- Excel-/PDF-Jahresberichte mit Logos, Versand per Mail, Jahresfreigabe mit archivierter Kopie
- QR-Etiketten je Maschine, Datenblätter je KSS, CSV-Import und -Export
- Benutzer mit Rollen (Benutzer, Meister, Admin), Zwei-Faktor-Anmeldung, tägliches Backup

Technik: Python 3.12 (Standardbibliothek-HTTP-Server, SQLite), Vanilla-JavaScript ohne Build-Schritt,
openpyxl für Excel, LibreOffice für PDF, Docker.

## Starten

Mit Docker (empfohlen, enthält LibreOffice für die PDF-Berichte): siehe [DEPLOY.md](DEPLOY.md). Ein fertiges Image
für amd64 und arm64 liegt unter `ghcr.io/skarhand/kss-kontrolle` – es reicht die `docker-compose.yml`:

```bash
mkdir kss-app && cd kss-app
curl -O https://raw.githubusercontent.com/Skarhand/kss-kontrolle/main/docker-compose.yml
mkdir -p data backup && sudo chown 1000:1000 data backup
docker compose up -d
```

Danach <http://localhost:8080> öffnen und als `admin` anmelden (Passwortfeld leer lassen, dann wird das Passwort
festgelegt). Eigene Werte (öffentliche Adresse, Admin-Name, Port, Backup-Laufwerk) gehören in eine
`docker-compose.override.yml`.

Ohne Docker zum Ausprobieren (Python 3.12, `pip install -r requirements.txt`; PDF-Berichte brauchen LibreOffice):

```bash
python3 server.py
```

Danach im Browser öffnen: <http://localhost:8080>. Anderer Port: `python3 server.py --port 9000`.
Nur lokal erreichbar: `--host 127.0.0.1`. Alle Daten liegen in `kss.db` (SQLite) neben `server.py`, oder unter dem
Pfad aus der Umgebungsvariable `KSS_DB`.

## Lizenz

GNU Affero General Public License v3.0, siehe [LICENSE](LICENSE). Wer die App verändert und anderen über das Netz
zur Verfügung stellt, muss ihnen den geänderten Quellcode anbieten.

## Auf dem Handy installieren

Die App ist eine installierbare Web-App (PWA) mit eigenem Symbol und Vollbild ohne Adressleiste:

- **iPhone / iPad (Safari):** Adresse der App öffnen → Teilen-Symbol → *Zum Home-Bildschirm*.
- **Android (Chrome):** Seite öffnen → Menü ⋮ → *App installieren* (bzw. *Zum Startbildschirm hinzufügen*).
- **PC (Chrome / Edge):** Installieren-Symbol rechts in der Adressleiste.

Messwerte werden nie auf dem Gerät zwischengespeichert, sie gehen immer direkt an den Server.
Auf dem iPhone muss man sich in der installierten App einmal neu anmelden (iOS trennt sie von Safari).

## Version

Die Versionsnummer steht in der Datei `VERSION`, wird auf der Anmeldeseite und im Benutzermenü angezeigt und von
`/api/health` zurückgegeben. Bei jeder neuen Version dort hochzählen: Das leert den Offline-Cache der installierten
Apps, und sie laden die neue Oberfläche automatisch.

Docker-Image veröffentlichen: Commit mit neuer `VERSION` pushen, dann den passenden Tag, z. B.
`git tag v1.31.4 && git push origin v1.31.4`. GitHub Actions baut daraus `ghcr.io/skarhand/kss-kontrolle:1.31.4`,
`:1.31` und `:latest`.

| Version | Änderungen                                                                                                                             |
|---------|----------------------------------------------------------------------------------------------------------------------------------------|
| 1.31.4  | Für GitHub vorbereitet: AGPL-3.0, allgemeine docker-compose.yml, eigene Werte in docker-compose.override.yml                                               |
| 1.31.3  | Nitrat im Ansetzwasser wird nicht mehr abgefragt (auch beim Neuansatz keine Pflicht mehr)                                                                  |
| 1.31.2  | Messmittel-Art „Kombi-Teststreifen (Nitrit/pH/Wasserhärte)“                                                                                                |
| 1.31.1  | Rundgang: nach jeder Messung Versand-Dialog mit WhatsApp an die zuständige Person; Zuständige oben in der Liste                                            |
| 1.31.0  | Wöchentlicher Routine-Rundgang (eigene Berechtigung): alle Maschinen messen/auslassen, danach PDFs an Verwalter und Auswertung an Meister                  |
| 1.30.0  | Admin-Bereich mit Untermenüs: Stammdaten, Personen, Protokoll, Einstellungen (Allgemein, Prüfung, Mail, Datensicherung & Import, QR-Etiketten, Bemerkungen)|
| 1.29.0  | Messmittel mit Prüfungen, Unterweisungen je Person, Aufbewahrungsfrist, Jahresfreigabe mit archiviertem PDF/Excel                               |
| 1.28.1  | Ansetzwasser-Felder nicht mehr bei „Wasser aufgefüllt“                                                                                          |
| 1.28.0  | Sichtprüfung als Checkliste, Nitrat/Nitrit im Ansetzwasser, Gründe Teilaustausch/Systemreinigung/Nachmessung, Sollwerte je KSS                  |
| 1.27.0  | ISO 9001: Änderungsprotokoll, Stornieren statt Löschen, Maßnahmen bei Abweichung mit Wirksamkeitsprüfung, Prüfstatus und wöchentliche Erinnerung|
| 1.26.0  | Zugänge sperren/entsperren unter Admin → Personen: gesperrte Personen werden abgemeldet und können sich nicht anmelden           |
| 1.25.1  | Einstellungen: Hinweis am Mail-Passwortfeld                                                                                      |
| 1.25.0  | Mailserver (SMTP) unter Admin → Einstellungen eintragen und testen, Passwort verschlüsselt; .env nur noch als Rückfall           |
| 1.24.1  | Einstellungen: „Bericht jetzt senden“ heißt jetzt „Testmail senden“                                                              |
| 1.24.0  | Tägliches Backup (Datenbank + CSV/JSON) in ein frei wählbares Ziel, Status und „Backup jetzt erstellen“ in den Einstellungen     |
| 1.23.0  | Benutzermenü „Fehler melden / Vorschlag“: Meldung per E-Mail an die Adresse aus Admin → Einstellungen                            |
| 1.22.0  | Personen verstecken: nicht in „Ausführende Fachkraft“ und im Versand, Anmeldung bleibt möglich                                      |
| 1.21.0  | Zwei-Faktor-Anmeldung (Authenticator-App, Notfall-Codes): Pflicht für Admins und Meister, freiwillig für Benutzer                   |
| 1.20.0  | Passwort zurücksetzen durch Admin: Einmal-Passwort, beim nächsten Anmelden muss ein neues vergeben werden                             |
| 1.19.2  | Datenschutz: normale Benutzer sehen keine Kontaktdaten anderer, Versand nur an die zuständige Fachkraft                               |
| 1.19.1  | QR-Etiketten: einstellbarer Rand (mm) rundum, Inhalt wird eingepasst                                                                   |
| 1.19.0  | Admin → Personen: Fachkräfte und Benutzer zusammengeführt, jede Anmeldung gehört zu einer Fachkraft (E-Mail/Handy nur noch dort)  |
| 1.18.0  | Rolle „Meister“ (alle Maschinen, Messungen, Berichte; kein Admin-Bereich); Berichte-Menü im Reiter Messungen                         |
| 1.17.0  | Admin → Berichte: Excel oder PDF für jedes Jahr oder einen freien Zeitraum, alle Maschinen oder eine                                    |
| 1.16.2  | pH außerhalb 8,5–9,5 ebenfalls im kräftigen Ampel-Rot                                                                                  |
| 1.16.1  | Nitrit ab 20 mg/l im kräftigen Ampel-Rot (App, Excel, PDF)                                                                           |
| 1.16.0  | Ampel für die errechnete Konzentration (App, Excel, PDF)                                                                               |
| 1.15.0  | Automatische Abmeldung nach 3 Stunden ohne Aktivität                                                                                   |
| 1.14.1  | Freigeschaltete Maschinen gelten bis zum Abmelden statt bis Mitternacht                                                                |
| 1.14.0  | Nicht-Admins sehen unter „Messungen“ nur heute per QR-Etikett oder eigener Messung freigeschaltete Maschinen                           |
| 1.13.1  | QR-Etiketten: Kontrollkästchen „Alle“ statt „alle/keine“                                                                               |
| 1.13.0  | QR-Etiketten je Maschine (Admin → QR-Etiketten): Scan öffnet „Neue Messung“ mit vorausgewählter Maschine                               |
| 1.12.0  | Bericht-Überschrift „Kühlschmiermittel Dokumentation“; Kopf (mit Logos) und Fußzeile auf jeder Druckseite                              |
| 1.11.0  | Berichte zusätzlich als PDF; im Versand-Dialog „Bericht als PDF mailen“ an ausgewählte Fachkräfte                                      |
| 1.10.3  | Automatische Mail nach einer Messung nur noch an den Verwalter der Dokumente                                                           |
| 1.10.2  | Keine automatische Mail mehr an die ausführende Fachkraft (Versand-Dialog genügt)                                                      |
| 1.10.1  | Import: Plausibilitätsprüfung für Refraktometerwert (0,5–3) und errechnete Konzentration (≤ 30 %); Altdaten-Konzentrationen korrigiert |
| 1.10.0  | Benutzer mit Fachkraft verknüpfbar; „Ausführende Fachkraft“ ist bei „Neue Messung“ vorausgewählt                                       |
| 1.9.2   | Standardbemerkungen über eigenen Dialog mit Häkchen (Android), Übernehmen schließt das Fenster                                         |
| 1.9.1   | Excel: Grundschrift Arial, Sterne auch im Übersichtsblatt, Spalte „Erfasst von“ entfernt                                               |
| 1.9.0   | Zusätze (z. B. Wasser-Aufhärter) unter Admin → Kühlschmierstoffe; bei jeder Messung Zusatz und Menge erfassbar                         |
| 1.8.0   | Standardbemerkungen unter Admin → Bemerkungen pflegbar                                                                                 |
| 1.7.0   | Auswahlliste mit Standardbemerkungen bei Neue Messung                                                                                  |
| 1.6.5   | Excel: Spalte „Ausführende Fachkraft“, Optik-Sterne mit Zahl und eigener Schrift (sichtbar in PlanMaker)                               |
| 1.6.4   | Excel: Logos größer, rechtsbündig untereinander (Vorlage aus PlanMaker), Zeichnungen im Excel-Format mit xdr-Präfix                    |
| 1.6.3   | Excel: Logos in PlanMaker an richtiger Stelle und in richtiger Größe                                                                   |
| 1.6.2   | Excel: Logos auch in SoftMaker PlanMaker sichtbar, leerer Rand um Logos wird abgeschnitten                                             |
| 1.6.1   | Handy: Benutzer steht oben rechts neben dem Titel                                                                                      |
| 1.6.0   | Nach jeder Messung: Jahreshistorie der Maschine an Verwalter, zuständige und ausführende Fachkraft                                     |
| 1.5.0   | Neues App-Icon und Logo (Tropfen mit Messuhr)                                                                                          |
| 1.4.0   | Installierbar als App (iOS / Android), Versionsnummer                                                                                  |
| 1.3.0   | PDF-Datenblätter je Kühlschmierstoff                                                                                                   |
| 1.2.0   | Excel-Jahresbericht per Mail nach jeder Messung, Logos, Einstellungen, Import im Admin                                                 |
| 1.1.0   | Benutzerverwaltung mit Anmeldung und Passwort-Reset per Mail                                                                           |
| 1.0.0   | Erfassung, Messungstabelle, Stammdaten, CSV-Import, Docker                                                                             |

## Anmeldung

Die App hat eine eigene Benutzerverwaltung. Erster Administrator ist `admin` (Umgebungsvariable `ADMIN_USER`).
Bei der ersten Anmeldung bleibt das Passwortfeld leer, dann wird das Passwort festgelegt. „Passwort vergessen“
verschickt einen Link per Mail (Mailserver unter *Admin → Einstellungen → E-Mail-Versand* oder in `.env`). Details: [DEPLOY.md](DEPLOY.md).
Ein Admin kann unter *Admin → Personen* (⟲) ein Passwort zurücksetzen: Die App zeigt ein Einmal-Passwort, mit dem
sich die Person anmeldet und sofort ein neues Passwort vergeben muss; vorher ist alles andere gesperrt.

**Zugang sperren** (*Admin → Personen*, 🔒/🔓): Die Person wird sofort auf allen Geräten abgemeldet und kann sich
nicht mehr anmelden (auch nicht über „Passwort vergessen“). Messungen und Stammdaten bleiben erhalten; Entsperren
stellt den Zugang mit dem bisherigen Passwort wieder her. Den eigenen Zugang und den letzten Admin kann man nicht sperren.

**Zwei-Faktor-Anmeldung** (Benutzermenü → „Zwei-Faktor-Anmeldung“): Nach dem Passwort wird ein 6-stelliger Code aus
einer Authenticator-App abgefragt (Microsoft/Google Authenticator, 2FAS …). Beim Einrichten gibt es 10 Notfall-Codes
für den Fall, dass das Handy fehlt. Für **Admins und Meister Pflicht** (sie werden bei der nächsten Anmeldung zur
Einrichtung aufgefordert), für Benutzer freiwillig. Handy verloren: ein Admin setzt die Zwei-Faktor-Anmeldung unter
*Admin → Personen* (📵) zurück. Ein Passwort-Link per Mail meldet bei aktiver Zwei-Faktor-Anmeldung nicht direkt an.

Nach **3 Stunden ohne Aktivität** wird man automatisch abgemeldet (einstellbar über `INAKTIV_MINUTEN` in `auth.py`);
die Anmeldeseite nennt den Grund. Freigeschaltete Maschinen verfallen dabei, sofern man auf keinem anderen Gerät
mehr angemeldet ist.

**Rollen** (Admin → Personen → Rolle):

| Rolle | Darf |
|---|---|
| Benutzer | Messungen erfassen; unter *Messungen* nur selbst freigeschaltete Maschinen (QR-Etikett oder eigene Messung); sieht von anderen nur Namen, versendet nur an die zuständige Fachkraft |
| Meister | Messungen erfassen; alle Maschinen, Messungen und Kontaktdaten sehen; Berichte (Jahr/Zeitraum, Excel/PDF); Prüfstatus |
| Administrator | zusätzlich Messungen stornieren und der Admin-Bereich (Stammdaten, Personen, Einstellungen, Import, Etiketten, Protokoll) |

## Bereiche

| Bereich          | Inhalt                                                                                                                                                                                                                                                                                                                                                                                            |
|------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Neue Messung** | Maschine, ausführende Fachkraft, Datum, Grund (Wasser aufgefüllt / Neuansatz / Teilaustausch / Systemreinigung / Nachmessung; Routine nur im Rundgang), Refraktometer-Ablesewert, Nitrit, pH, Wasserhärte, optische Kontrolle (0–5 Sterne), zugegebener Zusatz mit Menge, Bemerkung (mit Auswahlliste für Standardbemerkungen, gepflegt unter *Admin → Einstellungen → Standardbemerkungen*). Die Konzentration wird automatisch als *Ablesewert × Refraktometerwert des KSS* berechnet. |
| **Messungen**    | Tabelle aller Messungen mit Filter nach Maschine und Zeitraum, CSV-Export, Excel-Jahresbericht, Versand einzelner Messungen.                                                                                                                                                                                                                                                                      |
| **Admin**        | **Stammdaten** (Maschinen; Kühlschmierstoffe mit Logo, Datenblättern, Sollwerten und Zusätzen; Messmittel), **Personen** (Fachkräfte, Anmeldung, Rolle, Unterweisungen), **Protokoll** und **Einstellungen** mit den Untermenüs Allgemein (Firma, Logo, Anschrift, Empfänger), Prüfung & Erinnerung, E-Mail-Versand, Datensicherung & Import, QR-Etiketten und Standardbemerkungen. |

Datenblätter (PDF, max. 20 MB) lädt der Admin unter *Admin → Stammdaten → Kühlschmierstoffe* über 📄 hoch. Alle Benutzer sehen sie bei *Neue Messung* im Infokasten der Maschine und können sie dort öffnen.

Nach jeder neuen Messung geht die Jahreshistorie der gemessenen Maschine als Excel automatisch an den *Verwalter der Dokumente* (Admin → Einstellungen), als Excel und als PDF. Im Versand-Dialog nach dem Speichern schickt „Bericht als PDF mailen“ den Bericht an die angehakten Fachkräfte. Der Bericht des laufenden Jahres lässt sich unter *Messungen → Excel-Bericht* herunterladen (mit Maschinenfilter nur diese Maschine). Admins und Meister erstellen im Reiter *Messungen* unter „Berichte“ Berichte für jedes Jahr oder einen freien Zeitraum (von–bis), für alle Maschinen oder eine, als Excel oder PDF.

## QR-Etiketten

Unter *Admin → Einstellungen → QR-Etiketten* entstehen Etiketten für die Maschinen: QR-Code, Arbeitsplatz, Maschinenname und
wahlweise das Firmenlogo. Breite, Höhe und Rand in mm sind frei wählbar (vorbelegt 130 × 30 mm, Rand 3 mm), ebenso die Anzahl je
Maschine. „Etiketten drucken“ erzeugt pro Etikett eine Druckseite genau in dieser Größe – im Druckdialog den
Etikettendrucker wählen oder als PDF speichern.

Der QR-Code enthält `PUBLIC_URL/#messung?maschine=<Arbeitsplatz>`. Beim Scannen öffnet sich die App (nach
Anmeldung) direkt bei *Neue Messung* mit ausgewählter Maschine. Ändert sich die Arbeitsplatznummer einer Maschine,
muss ihr Etikett neu gedruckt werden.

## Sichtbarkeit unter „Messungen“

Admins sehen alle Maschinen. Normale Benutzer sehen unter *Messungen* (Tabelle, CSV, Excel) nur die Maschinen, die
sie freigeschaltet haben: durch Scannen des QR-Etiketts oder durch eine eigene Messung. Jede weitere Maschine
kommt dazu; beim **Abmelden** verfallen alle Freigaben. *Neue Messung* bietet weiterhin alle Maschinen an.

## Grenzwerte

- **Nitrit:** Warnung ab 20 mg/l
- **pH:** gut zwischen 8,5 und 9,5
- **Errechnete Konzentration (Ampel):** unter 5 % rot · 5 bis unter 6,5 % gelb · 6,5 bis 9 % grün ·
  über 9 bis unter 10 % gelb · ab 10 % rot. Eingefärbt in der Messungstabelle, bei „Neue Messung“ und im Excel-/PDF-Bericht.


Das sind die allgemeinen Werte; hat ein KSS Sollwerte laut Datenblatt, gelten diese (siehe „Nachweise“).
Die Werte stehen oben in `server.py` (`NITRIT_GRENZE`, `PH_MIN`, `PH_MAX`, `KONZ_AMPEL`, `NITRAT_GRENZE`).

## Versand

Nach dem Speichern (und in der Tabelle über ✉) öffnet sich ein Versanddialog. Die für die Maschine zuständige Fachkraft ist vorausgewählt.

- **E-Mail:** öffnet das Mailprogramm mit Empfängern, Betreff und Messwerten.
- **WhatsApp:** öffnet je Fachkraft einen Chat mit vorausgefülltem Text (Handynummer im Admin nötig).
- **Text kopieren:** für Teams, Signal o. Ä.

Abgeschickt wird erst nach Bestätigung im jeweiligen Programm. Ein automatischer Versand (z. B. Teams-Webhook oder SMTP) ist noch offen und kann ergänzt werden, sobald der Messenger festgelegt ist.

## E-Mail-Versand

Der Mailserver wird unter **Admin → Einstellungen → E-Mail-Versand** eingetragen (Server, Port, Verschlüsselung,
Benutzer, Passwort, Absender). „Verbindung testen“ meldet sich mit den eingetragenen Werten an, ohne etwas zu
senden; „Testmail senden“ schickt danach den Jahresbericht an den Verwalter.

- Das Passwort wird nie angezeigt; Feld leer lassen = gespeichertes Passwort bleibt.
- Es liegt verschlüsselt in der Datenbank, der Schlüssel in `data/geheim.key`. Die Backups enthalten nur die
  Datenbank – nach einer Wiederherstellung auf einem neuen Server das Passwort einmal neu eingeben.
- Bleibt „Mailserver“ leer, gelten die `SMTP_*`-Werte aus der `.env` (wie bisher).

## Wöchentlicher Routine-Rundgang

Die wöchentliche Routinemessung läuft als eigener **Rundgang** (Reiter *Routine*). Ihn dürfen nur Admins und Personen
mit dem Haken „Darf den wöchentlichen Routine-Rundgang durchführen“ (*Admin → Personen*). Bei „Neue Messung“ steht
„Wöchentliche Routinemessung“ nicht mehr als Grund zur Wahl; dort ist der Grund jetzt immer selbst auszuwählen.

- **Starten:** Alle Maschinen in Betrieb kommen auf die Liste. Es gibt immer nur einen offenen Rundgang.
- **Messen:** „Messen“ öffnet das Messformular mit fester Maschine und Grund; nach dem Speichern (und ggf. der
  Maßnahme bei Abweichung) geht es zurück zur Liste. Ein QR-Scan einer offenen Maschine startet ebenfalls die
  Rundgang-Messung. Nach jeder Messung öffnet sich wie gewohnt der Versand-Dialog (WhatsApp an die zuständige
  Person, ganz oben); „Weiter zum Rundgang“ führt zurück zur Liste. Die automatische Bericht-Mail an den Verwalter
  kommt dagegen gesammelt nach dem Abschluss.
- **Auslassen:** Eine Maschine lässt sich für diesen Rundgang mit Grund auslassen (z. B. steht, Reparatur) und das
  wieder zurücknehmen. Eine stornierte Rundgang-Messung macht die Maschine wieder offen.
- **Abschließen** (erst wenn nichts mehr offen ist): Der Verwalter bekommt die Jahreshistorie jeder gemessenen Maschine
  als PDF (eine Mail, alle Anhänge); Verwalter und Meister bekommen eine Auswertung: gemessen/ausgelassen,
  Konzentration (Ø, Spanne, Ampel), Nitrit, pH, Auffälligkeiten mit Maßnahmen und deutliche Veränderungen zur Vormessung.
- **Abbrechen** (nur Admins): Messungen bleiben, es gehen keine Mails raus.

## Nachweise (ISO 9001, TRGS 611)

- **Sollwerte je KSS** (*Admin → Stammdaten → Kühlschmierstoffe*, laut Herstellerdatenblatt): Konzentration von–bis und
  pH von–bis. Ampel dann: grün im Sollbereich, gelb bis 1,5 Prozentpunkte darunter bzw. 1 darüber, sonst rot.
  Ohne Eintrag gelten die allgemeinen Grenzen (6,5–9 %, pH 8,5–9,5). Jede Messung speichert die zum Messzeitpunkt
  gültigen Sollwerte, spätere Änderungen verändern alte Bewertungen nicht.
- **Ansetzwasser:** Bei *Neuansatz, Teilaustausch, Systemreinigung* lässt sich optional Nitrit im Ansetzwasser
  erfassen. Nitrat im Ansetzwasser wird nicht mehr abgefragt (entfällt Anfang 2027 aus der Richtlinie); früher
  erfasste Werte bleiben in Berichten und Export erhalten.
- **Abweichung** = Nitrit ≥ 20 mg/l, pH außerhalb des Sollbereichs, Konzentration im roten Bereich, Optik ≤ 1 Stern,
  eine angehakte Auffälligkeit der **Sichtprüfung** (Geruch, Schaum, Fremdöl, Verfärbung, Entmischung, Schleim,
  Verschmutzung) oder ein (früher erfasster) Nitratwert im Ansetzwasser über 50 mg/l. Nach dem Speichern einer solchen Messung fragt die App, **welche Maßnahme** ergriffen wurde
  (Auswahl + Freitext, „Später erfassen“ möglich). Die **nächste Messung** an der Maschine bewertet die Maßnahme
  automatisch als wirksam (keine Abweichung mehr) oder nicht wirksam. Status je Messung in der Spalte „Maßnahme“;
  im Excel-/PDF-Bericht steht die Maßnahme in der Bemerkung.
- **Stornieren statt Löschen:** Messungen werden nie gelöscht. Admins stornieren mit Grund (⊘); stornierte Messungen
  fehlen in Berichten und lassen sich unter *Messungen* mit „Stornierte“ einblenden. Maschinen mit Messungen
  lassen sich nicht löschen, sondern nur auf **„Außer Betrieb“** setzen.
- **Änderungsprotokoll** (*Admin → Protokoll*): Messungen, Maßnahmen, Stornos, Stammdaten, Personen, Zugänge,
  Einstellungen und Importe – mit Zeit und Benutzer, nicht änderbar.
- **Messmittel** (*Admin → Stammdaten → Messmittel*, ISO 9001 7.1.5): Refraktometer, pH-Geräte, Teststreifen mit Prüfintervall
  (Monate) bzw. Haltbarkeitsdatum. Prüfungen/Kalibrierungen mit ✓ erfassen (Datum, Art, Ergebnis). Bei „Neue Messung“
  werden die verwendeten Messmittel angehakt (das Gerät merkt sich die Auswahl). Eine Messung mit fälligem,
  abgelaufenem oder zuletzt „nicht in Ordnung“ geprüftem Messmittel gilt als Abweichung. Verwendete Messmittel lassen
  sich nicht löschen, nur „Außer Betrieb“ setzen.
- **Unterweisungen** (*Admin → Personen → + Unterweisung*, GefStoffV § 14): Datum, Thema, Unterweisender und
  Teilnehmer (mehrere auf einmal). Fällig nach dem Intervall aus den Einstellungen (Standard 12 Monate); Status in der
  Personenliste und im Prüfstatus. Die unterschriebene Teilnehmerliste weiterhin auf Papier aufbewahren.
- **Jahresfreigabe** (*Messungen → Berichte*): Der Admin prüft den Jahresbericht und gibt ihn frei; die App archiviert
  PDF und Excel unveränderlich mit SHA-256-Prüfsumme (im Protokoll). Kommen danach Messungen, Stornos oder Maßnahmen
  für das Jahr hinzu, steht „danach geändert“ – dann neu freigeben (alte Fassungen bleiben). Die
  **Aufbewahrungsfrist** (Standard 10 Jahre nach Jahresende, *Einstellungen*) steht dabei; gelöscht wird nichts.
- **Prüfstatus** (*Messungen*, für Admins und Meister): Maschinen ohne Messung seit mehr als dem Prüfintervall
  (Standard 7 Tage), offene Abweichungen, fällige Messmittel und Unterweisungen. Die **wöchentliche Erinnerungsmail** an den Verwalter (Standard montags
  07:00, *Admin → Einstellungen → Prüfung & Erinnerung*) kommt nur, wenn es etwas zu tun gibt.

## Backup

Die App sichert sich jeden Tag selbst (Standard 03:00 Uhr) in das Backup-Ziel aus **Admin → Einstellungen → Datensicherung & Import →
Tägliches Backup** (Standard `/mnt/kss-backup`, in `docker-compose.yml` auf `./backup` gelegt; für ein Netzlaufwerk
in der `docker-compose.override.yml` dessen Mountpunkt einbinden).
Ziel, Uhrzeit (leer = aus) und Aufbewahrung (Standard 30 Tage) gelten sofort, ohne Neustart.

Jede Sicherung ist eine Datei `kss-backup-JJJJ-MM-TT_HHMMSS.tar.gz` mit:

- `kss.db` – komplette Datenbank inkl. Logos, Datenblättern und Konten (für eine Wiederherstellung)
- `messungen.csv` – alle Messungen, lesbar in Excel/PlanMaker
- `daten.json` – Stammdaten und Messungen als JSON

`letztes-backup.txt` im Ziel zeigt die letzte erfolgreiche Sicherung. Schlägt das Backup dreimal hintereinander
fehl (alle 10 Minuten ein Versuch), bekommt der Verwalter der Dokumente eine Mail.

**Schutz vor falschem Ziel:** Gesichert wird nur, wenn im Ziel die Datei `.kss-backup-ziel` liegt. Ist das
Netzlaufwerk nicht gemountet, fehlt sie – dann schreibt die App nichts und meldet den Fehler in den Einstellungen.
Einmalig anlegen mit „Als Backup-Ziel einrichten“ (nur, wenn das Laufwerk wirklich eingebunden ist).

Der Container sieht nur eingebundene Ordner: Ein neues Ziel zuerst in `docker-compose.yml` unter `volumes`
einbinden, dann in den Einstellungen eintragen.

Sofort-Backup: Button „Backup jetzt erstellen“ oder `docker exec kss-app python sicherung.py`

**Wiederherstellen:**

```bash
docker compose stop
tar -xzf backup/kss-backup-<datum>.tar.gz -C /tmp kss.db
cp /tmp/kss.db data/kss.db && rm -f data/kss.db-wal data/kss.db-shm
docker compose start
```

## Import alter Daten

CSV mit Kopfzeile, Trennzeichen `;` oder `,`, UTF-8 oder Windows-Kodierung (Excel). Erkannte Spalten:
`Datum` (Pflicht), `Arbeitsplatz` oder `Maschine` (Pflicht), `Konzentration gemessen` (Pflicht), `Fachkraft`, `Grund`, `Refraktometerwert`, `Nitrit`, `pH`, `Wasserhärte`, `Optik`, `Bemerkung`.
Die Maschinen müssen vorher im Admin angelegt sein. Vor dem Import zeigt ein Probelauf, welche Zeilen übernommen werden.