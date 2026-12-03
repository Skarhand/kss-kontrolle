# Betrieb mit Docker

Die App läuft als ein Container. Sie spricht nur HTTP auf Port 8080; für den Zugriff von außen gehört ein
Reverse-Proxy mit HTTPS davor (z. B. Caddy, Traefik, nginx, Pangolin).

## 1. Einrichten

Das Image `ghcr.io/skarhand/kss-kontrolle` (amd64 und arm64) baut GitHub bei jeder neuen Version. Gebraucht wird
nur die `docker-compose.yml`:

```bash
mkdir kss-app && cd kss-app
curl -O https://raw.githubusercontent.com/Skarhand/kss-kontrolle/main/docker-compose.yml
mkdir -p data backup && sudo chown 1000:1000 data backup   # der Container läuft als UID/GID 1000
```

Wer lieber selbst baut: Repository klonen und in der `docker-compose.override.yml` `build: .` eintragen.

Eigene Werte in eine `docker-compose.override.yml` schreiben (wird automatisch dazugeladen, ist in `.gitignore`):

```yaml
services:
  kss-app:
    environment:
      PUBLIC_URL: "https://kss.example.de"   # für Links in Mails („Passwort vergessen“)
      ADMIN_USER: "admin"                      # erster Administrator
      COOKIE_SECURE: "true"                    # hinter HTTPS
    ports: !override
      - "8080:8080"
```

Starten:

```bash
docker compose up -d
```

## 2. Erste Anmeldung

- Beim ersten Start wird der Administrator aus `ADMIN_USER` angelegt. Er meldet sich mit leerem Passwortfeld an und
  legt sein Passwort fest; danach richtet er die Zwei-Faktor-Anmeldung ein (Pflicht für Admins und Meister).
- Unter *Admin → Einstellungen* Firma, Logo, Verwalter der Dokumente und den Mailserver eintragen,
  unter *Admin → Stammdaten* Kühlschmierstoffe, Maschinen und Messmittel, unter *Admin → Personen* die Fachkräfte.

## 3. Mailversand

Der Mailserver wird in der App unter *Admin → Einstellungen → E-Mail-Versand* eingetragen (Passwort verschlüsselt
gespeichert). Alternativ `.env` nach Vorlage `.env.example` anlegen; Werte aus der App haben Vorrang.

## 4. Backup

Die App sichert sich täglich selbst (Standard 03:00 Uhr) nach `/mnt/kss-backup` im Container, in
`docker-compose.yml` auf `./backup` gelegt. Für ein Netzlaufwerk dessen Mountpunkt in der Override-Datei einbinden:

```yaml
services:
  kss-app:
    volumes:
      - type: bind
        source: /mnt/mein-nas/kss-backup
        target: /mnt/kss-backup
        bind:
          propagation: rslave
```

Danach in der App unter *Einstellungen → Datensicherung & Import* „Als Backup-Ziel einrichten“ (legt die
Kennungsdatei an, ohne die nicht gesichert wird). Wiederherstellen: siehe README, Abschnitt „Backup“.

## 5. Update

```bash
docker compose pull && docker compose up -d
```

Bestimmte Version statt `latest`: in der Override-Datei `image: ghcr.io/skarhand/kss-kontrolle:1.31` (oder `:1.31.4`).

Datenbankänderungen werden beim Start automatisch nachgezogen. Vorher ein Backup („Backup jetzt erstellen“).

## 6. Installierbare App (PWA)

Browser laden Manifest und Service Worker ohne Anmeldung: `/manifest.webmanifest`, `/sw.js`, `/icons/*` müssen
daher ohne vorgeschaltete Proxy-Authentifizierung erreichbar sein. Die App hat ihre eigene Anmeldung mit Sperre
nach Fehlversuchen und optionaler Zwei-Faktor-Anmeldung.
