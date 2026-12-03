#!/usr/bin/env python3
"""KSS-App: Erfassung von Kühlschmierstoff-Messwerten an CNC-Maschinen.

Nur Python-Standardbibliothek. Start:  python3 server.py [--port 8080] [--host 0.0.0.0]
Die Daten liegen in kss.db neben diesem Skript, oder unter dem Pfad aus KSS_DB.
"""
import argparse
import base64
import binascii
import calendar
import csv
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time
from datetime import date, datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import auth
import sicherung

BASE = Path(__file__).resolve().parent
STATIC = BASE / "static"
VERSION = (BASE / "VERSION").read_text().strip() if (BASE / "VERSION").is_file() else "dev"
MIT_VERSION = {"index.html", "sw.js"}  # Platzhalter __VERSION__ wird beim Ausliefern ersetzt
DB_PATH = Path(os.environ.get("KSS_DB", BASE / "kss.db"))

ADMIN_USER = os.environ.get("ADMIN_USER", "admin").strip()
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "false").lower() == "true"
COOKIE_NAME = "kss_sitzung"

NITRIT_GRENZE = 20.0      # mg/l, Warnung ab diesem Wert (TRGS 611)
PH_MIN, PH_MAX = 8.5, 9.5
# Ampel errechnete Konzentration (%): unter 5 rot, bis unter 6,5 gelb, 6,5–9 grün, über 9 bis unter 10 gelb, ab 10 rot
KONZ_AMPEL = {"rot_unter": 5.0, "gelb_unter": 6.5, "gruen_bis": 9.0, "rot_ab": 10.0}
FAKTOR_MIN, FAKTOR_MAX = 0.5, 3.0  # plausibler Bereich für Refraktometerwerte
KONZ_MAX = 30.0                    # höher ist bei wassermischbaren KSS praktisch ausgeschlossen
GRUENDE = ["Wöchentliche Routinemessung", "Wasser aufgefüllt", "Neuansatz", "Teilaustausch", "Systemreinigung",
           "Nachmessung"]
# Die wöchentliche Routinemessung gibt es nur noch im Routine-Rundgang (eigene Berechtigung);
# bei „Neue Messung“ stehen nur die übrigen Gründe zur Wahl. Importierte Altdaten behalten ihren Grund.
ROUTINE_GRUND = "Wöchentliche Routinemessung"
GRUENDE_AUSWAHL = [g for g in GRUENDE if g != ROUTINE_GRUND]
# Bei diesen Gründen wird neu angesetzt: Nitrat/Nitrit des Ansetzwassers erfassen (beim Nachfüllen nicht abgefragt)
GRUENDE_WASSER = ["Neuansatz", "Teilaustausch", "Systemreinigung"]
NITRAT_GRENZE = 50.0      # mg/l im Ansetz-/Nachfüllwasser (TRGS 611, entspricht Trinkwasser-Höchstwert)
# Tägliche Sichtprüfung: wahrnehmbare Veränderungen (DGUV Regel 109-003); jede angehakte gilt als Abweichung
SICHT_MERKMALE = ["Geruch auffällig", "Schaumbildung", "Fremdöl aufschwimmend", "Verfärbung",
                  "Entmischung / Aufrahmung", "Schleim / Bakterienbefall", "Starke Verschmutzung / Späne"]
# Auswahl im Dialog „Maßnahme bei Abweichung“ (ISO 9001, 10.2 Korrekturmaßnahmen; TRGS 611 bei Nitrit)
MASSNAHMEN = [
    "Konzentrat nachdosiert",
    "Wasser nachgefüllt (Konzentration gesenkt)",
    "Teilaustausch des KSS",
    "KSS komplett gewechselt / Neuansatz",
    "Inhibitor zugegeben (nach Absprache mit dem Hersteller)",
    "Fremdöl abgeskimmt",
    "Belüftet / umgewälzt",
    "Hersteller / Lieferant informiert",
    "Ursache gesucht und beseitigt",
]
# Messmittel (ISO 9001, 7.1.5): Geräte und Teststreifen, mit denen gemessen wird
MESSMITTEL_ARTEN = ["Refraktometer", "pH-Messgerät", "Kombi-Teststreifen (Nitrit/pH/Wasserhärte)", "pH-Teststreifen",
                    "Nitrit-Teststreifen", "Nitrat-Teststreifen",
                    "Thermometer", "Sonstiges"]
MM_PRUEFARTEN = ["Kalibrierung", "Verifizierung mit Referenz", "Nullabgleich (destilliertes Wasser)",
                 "Sichtprüfung / Funktion"]
MM_ERGEBNISSE = ["in Ordnung", "nicht in Ordnung"]
VORWARN_TAGE = 30  # so lange vorher gilt ein Messmittel oder eine Unterweisung als „bald fällig“
UNTERWEISUNG_THEMA = "Jährliche Unterweisung Kühlschmierstoffe (GefStoffV § 14, Betriebsanweisung)"
WOCHENTAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
# Vorbelegung der Standardbemerkungen; gepflegt werden sie unter Admin → Bemerkungen
BEMERKUNGEN = [
    "Alles in Ordnung",
    "Konzentration zu hoch! Bitte senken",
    "Konzentration zu niedrig! Bitte erhöhen",
    "Nitrit Werte viel zu hoch! Wasserwechsel empfohlen",
    "Bitte Öl abskimmen",
    "Wasser stark verunreinigt",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS fachkraefte (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    handy TEXT DEFAULT '',
    email TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS kss (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    hersteller TEXT DEFAULT '',
    refraktometer_faktor REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS zusaetze (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    hersteller TEXT DEFAULT '',
    einheit TEXT NOT NULL DEFAULT 'l',
    beschreibung TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS maschinen (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    arbeitsplatz TEXT NOT NULL UNIQUE,
    hersteller TEXT DEFAULT '',
    fachkraft_id INTEGER REFERENCES fachkraefte(id) ON DELETE SET NULL,
    tank_liter REAL,
    kss_id INTEGER REFERENCES kss(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS messungen (
    id INTEGER PRIMARY KEY,
    maschine_id INTEGER NOT NULL REFERENCES maschinen(id) ON DELETE CASCADE,
    datum TEXT NOT NULL,
    fachkraft TEXT NOT NULL,
    grund TEXT NOT NULL,
    brix REAL NOT NULL,
    refraktometer_faktor REAL NOT NULL,
    konzentration REAL NOT NULL,
    nitrit REAL,
    ph REAL,
    wasserhaerte REAL,
    optik INTEGER,
    bemerkung TEXT DEFAULT '',
    kss_name TEXT DEFAULT '',
    erstellt TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messungen_datum ON messungen(datum);
CREATE TABLE IF NOT EXISTS benutzer (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT DEFAULT '',
    pw_hash TEXT,                -- NULL = Passwort wird beim ersten Login festgelegt
    admin INTEGER NOT NULL DEFAULT 0,
    erstellt TEXT NOT NULL,
    letzter_login TEXT,
    fachkraft_id INTEGER REFERENCES fachkraefte(id) ON DELETE SET NULL  -- Vorauswahl bei Neue Messung
);
CREATE TABLE IF NOT EXISTS sitzungen (
    token_hash TEXT PRIMARY KEY,
    benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
    ablauf TEXT NOT NULL,
    zuletzt TEXT                 -- letzte Anfrage; nach auth.INAKTIV_MINUTEN ohne Anfrage abgemeldet
);
-- Zwei-Faktor: Zwischenschritt nach dem Passwort (bis der Code eingegeben ist) und Notfall-Codes
CREATE TABLE IF NOT EXISTS anmelde_schritte (
    token_hash TEXT PRIMARY KEY,
    benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
    ablauf TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notfallcodes (
    benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    PRIMARY KEY (benutzer_id, code_hash)
);
CREATE TABLE IF NOT EXISTS reset_tokens (
    token_hash TEXT PRIMARY KEY,
    benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
    ablauf TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS einstellungen (
    schluessel TEXT PRIMARY KEY,
    wert TEXT NOT NULL
);
-- Maschinen, die ein Benutzer (kein Admin) per QR-Etikett oder eigener Messung freigeschaltet hat (bis zum Abmelden)
CREATE TABLE IF NOT EXISTS freigaben (
    benutzer_id INTEGER NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
    maschine_id INTEGER NOT NULL REFERENCES maschinen(id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    PRIMARY KEY (benutzer_id, maschine_id, tag)
);
CREATE TABLE IF NOT EXISTS logos (
    id TEXT PRIMARY KEY,           -- 'firma' oder 'kss:<id>'
    mime TEXT NOT NULL,
    daten BLOB NOT NULL
);
-- Änderungsprotokoll (nur anhängen, nie ändern): wer hat wann was angelegt, geändert, storniert
CREATE TABLE IF NOT EXISTS protokoll (
    id INTEGER PRIMARY KEY,
    zeit TEXT NOT NULL,
    benutzer TEXT NOT NULL,
    aktion TEXT NOT NULL,
    objekt TEXT NOT NULL DEFAULT '',
    objekt_id INTEGER,
    text TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_protokoll_objekt ON protokoll(objekt, objekt_id);
CREATE TABLE IF NOT EXISTS messmittel (
    id INTEGER PRIMARY KEY,
    bezeichnung TEXT NOT NULL UNIQUE COLLATE NOCASE,
    art TEXT NOT NULL,
    seriennummer TEXT NOT NULL DEFAULT '',
    intervall_monate INTEGER,       -- Prüf-/Kalibrierintervall, leer = keine Prüfpflicht (z. B. Teststreifen)
    ablauf TEXT,                    -- Haltbarkeit (Teststreifen), leer = keine
    bemerkung TEXT NOT NULL DEFAULT '',
    ausser_betrieb INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messmittel_pruefungen (
    id INTEGER PRIMARY KEY,
    messmittel_id INTEGER NOT NULL REFERENCES messmittel(id) ON DELETE CASCADE,
    datum TEXT NOT NULL,
    art TEXT NOT NULL,
    ergebnis TEXT NOT NULL,
    bemerkung TEXT NOT NULL DEFAULT '',
    von TEXT NOT NULL,
    erfasst TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS unterweisungen (
    id INTEGER PRIMARY KEY,
    fachkraft_id INTEGER REFERENCES fachkraefte(id) ON DELETE SET NULL,
    name TEXT NOT NULL,             -- Name zum Zeitpunkt der Unterweisung (bleibt, falls die Person gelöscht wird)
    datum TEXT NOT NULL,
    thema TEXT NOT NULL,
    unterwiesen_von TEXT NOT NULL DEFAULT '',
    erfasst_von TEXT NOT NULL,
    erfasst TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_unterweisungen_fk ON unterweisungen(fachkraft_id);
-- Wöchentlicher Routine-Rundgang: alle Maschinen einmal messen (oder mit Grund auslassen)
CREATE TABLE IF NOT EXISTS rundgaenge (
    id INTEGER PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'offen',     -- offen | abgeschlossen | abgebrochen
    gestartet TEXT NOT NULL,
    gestartet_von TEXT NOT NULL,
    beendet TEXT,
    beendet_von TEXT,
    mail_status TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS rundgang_maschinen (
    rundgang_id INTEGER NOT NULL REFERENCES rundgaenge(id) ON DELETE CASCADE,
    maschine_id INTEGER NOT NULL REFERENCES maschinen(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'offen',     -- offen | gemessen | ausgelassen
    messung_id INTEGER,
    grund TEXT NOT NULL DEFAULT '',           -- warum ausgelassen
    zeit TEXT,
    von TEXT,
    PRIMARY KEY (rundgang_id, maschine_id)
);
-- Freigegebene Jahresberichte: unveränderliche Kopie (PDF + Excel) mit Prüfsumme
CREATE TABLE IF NOT EXISTS berichtsfreigaben (
    id INTEGER PRIMARY KEY,
    jahr INTEGER NOT NULL,
    zeit TEXT NOT NULL,
    benutzer TEXT NOT NULL,
    kommentar TEXT NOT NULL DEFAULT '',
    messungen INTEGER NOT NULL,
    offene INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    pdf BLOB NOT NULL,
    xlsx BLOB NOT NULL
);
-- Korrekturmaßnahmen zu Messungen mit Abweichung; Wirksamkeit prüft die nächste Messung der Maschine
CREATE TABLE IF NOT EXISTS massnahmen (
    id INTEGER PRIMARY KEY,
    messung_id INTEGER NOT NULL REFERENCES messungen(id) ON DELETE CASCADE,
    zeit TEXT NOT NULL,
    benutzer TEXT NOT NULL,
    massnahme TEXT NOT NULL,
    wirksam INTEGER,               -- NULL = noch nicht geprüft, 1 = wirksam, 0 = nicht wirksam
    pruef_messung_id INTEGER,
    geprueft TEXT,
    ergebnis TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_massnahmen_messung ON massnahmen(messung_id);
CREATE TABLE IF NOT EXISTS datenblaetter (
    id INTEGER PRIMARY KEY,
    kss_id INTEGER NOT NULL REFERENCES kss(id) ON DELETE CASCADE,
    dateiname TEXT NOT NULL,
    groesse INTEGER NOT NULL,
    hochgeladen TEXT NOT NULL,
    von TEXT NOT NULL DEFAULT '',
    daten BLOB NOT NULL
);
"""

EINSTELLUNGEN_STANDARD = {
    "firma_name": "",
    "firma_anschrift": "",
    "bericht_empfaenger": "",       # Verwalter der Dokumente, unter Admin → Einstellungen eintragen
    "feedback_empfaenger": "",      # Fehlermeldungen und Verbesserungsvorschläge (leer = Funktion aus)
    **sicherung.STANDARD,  # backup_ziel, backup_zeit (leer = aus), backup_tage
    "pruef_intervall": "7",          # Tage; danach gilt eine Maschine als überfällig (TRGS 611: wöchentlich)
    "erinnerung_wochentag": "0",     # 0 = Montag … 6 = Sonntag, leer = keine Erinnerungsmail
    "erinnerung_zeit": "07:00",
    "unterweisung_intervall": "12",  # Monate (GefStoffV § 14: mindestens jährlich)
    "aufbewahrung_jahre": "10",      # Aufbewahrungsfrist der Aufzeichnungen
}


def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.executescript(SCHEMA)
        if "zuletzt" not in {r["name"] for r in con.execute("PRAGMA table_info(sitzungen)")}:
            con.execute("ALTER TABLE sitzungen ADD COLUMN zuletzt TEXT")
        if "versteckt" not in {r["name"] for r in con.execute("PRAGMA table_info(fachkraefte)")}:
            # Versteckte Personen erscheinen nicht in Auswahllisten und im Versand (Anmeldung bleibt möglich)
            con.execute("ALTER TABLE fachkraefte ADD COLUMN versteckt INTEGER NOT NULL DEFAULT 0")
        b_spalten = {r["name"] for r in con.execute("PRAGMA table_info(benutzer)")}
        # Zwei-Faktor: Geheimnis der Authenticator-App, aktiv erst nach bestätigtem Code
        for spalte, typ in (("totp_secret", "TEXT"), ("totp_aktiv", "INTEGER NOT NULL DEFAULT 0"),
                            ("totp_schritt", "INTEGER NOT NULL DEFAULT 0")):
            if spalte not in b_spalten:
                con.execute(f"ALTER TABLE benutzer ADD COLUMN {spalte} {typ}")
        k_spalten = {r["name"] for r in con.execute("PRAGMA table_info(kss)")}
        # Sollwerte laut Herstellerdatenblatt (leer = allgemeine Grenzen der App)
        for spalte in ("konz_min", "konz_max", "ph_min", "ph_max"):
            if spalte not in k_spalten:
                con.execute(f"ALTER TABLE kss ADD COLUMN {spalte} REAL")
        m_spalten = {r["name"] for r in con.execute("PRAGMA table_info(messungen)")}
        # Sichtprüfung, Ansetzwasser und die bei der Messung geltenden Sollwerte (Stand zum Messzeitpunkt)
        for spalte, typ in (("sicht", "TEXT NOT NULL DEFAULT ''"), ("wasser_nitrat", "REAL"), ("wasser_nitrit", "REAL"),
                            ("messmittel", "TEXT NOT NULL DEFAULT ''"), ("messmittel_ids", "TEXT NOT NULL DEFAULT ''"),
                            ("messmittel_warnung", "TEXT NOT NULL DEFAULT ''"),
                            ("soll_konz_min", "REAL"), ("soll_konz_max", "REAL"), ("soll_ph_min", "REAL"),
                            ("soll_ph_max", "REAL")):
            if spalte not in m_spalten:
                con.execute(f"ALTER TABLE messungen ADD COLUMN {spalte} {typ}")
        # Stornieren statt Löschen (Nachweis), Maßnahmenpflicht nur für in der App erfasste Abweichungen
        for spalte, typ in (("storniert", "TEXT"), ("storno_von", "TEXT"), ("storno_grund", "TEXT"),
                            ("massnahme_pflicht", "INTEGER NOT NULL DEFAULT 0")):
            if spalte not in m_spalten:
                con.execute(f"ALTER TABLE messungen ADD COLUMN {spalte} {typ}")
        if "ausser_betrieb" not in {r["name"] for r in con.execute("PRAGMA table_info(maschinen)")}:
            # Stillgelegte Maschinen: keine Fälligkeit, nicht bei „Neue Messung“, Messungen bleiben erhalten
            con.execute("ALTER TABLE maschinen ADD COLUMN ausser_betrieb INTEGER NOT NULL DEFAULT 0")
        if "routine" not in {r["name"] for r in con.execute("PRAGMA table_info(benutzer)")}:
            # Darf den wöchentlichen Routine-Rundgang durchführen (Admins immer)
            con.execute("ALTER TABLE benutzer ADD COLUMN routine INTEGER NOT NULL DEFAULT 0")
        if "rundgang_id" not in {r["name"] for r in con.execute("PRAGMA table_info(messungen)")}:
            con.execute("ALTER TABLE messungen ADD COLUMN rundgang_id INTEGER")
        if "gesperrt" not in {r["name"] for r in con.execute("PRAGMA table_info(benutzer)")}:
            # Gesperrte Zugänge: Anmeldung, „Passwort vergessen“ und bestehende Sitzungen sind blockiert
            con.execute("ALTER TABLE benutzer ADD COLUMN gesperrt INTEGER NOT NULL DEFAULT 0")
        if "muss_aendern" not in {r["name"] for r in con.execute("PRAGMA table_info(benutzer)")}:
            # Nach Zurücksetzen durch einen Admin: Einmal-Passwort, das beim Anmelden ersetzt werden muss
            con.execute("ALTER TABLE benutzer ADD COLUMN muss_aendern INTEGER NOT NULL DEFAULT 0")
        if "meister" not in {r["name"] for r in con.execute("PRAGMA table_info(benutzer)")}:
            # Rolle „Meister“: sieht alle Maschinen und Berichte, aber keinen Admin-Bereich
            con.execute("ALTER TABLE benutzer ADD COLUMN meister INTEGER NOT NULL DEFAULT 0")
        if "fachkraft_id" not in {r["name"] for r in con.execute("PRAGMA table_info(benutzer)")}:
            con.execute("ALTER TABLE benutzer ADD COLUMN fachkraft_id INTEGER REFERENCES fachkraefte(id) ON DELETE SET NULL")
        spalten = {r["name"] for r in con.execute("PRAGMA table_info(messungen)")}
        if "erfasst_von" not in spalten:
            con.execute("ALTER TABLE messungen ADD COLUMN erfasst_von TEXT DEFAULT ''")
        # Zugegebener Zusatz: Name und Einheit als Kopie, damit die Historie beim Umbenennen bleibt
        for spalte, typ in (("zusatz", "TEXT DEFAULT ''"), ("zusatz_menge", "REAL"), ("zusatz_einheit", "TEXT DEFAULT ''")):
            if spalte not in spalten:
                con.execute(f"ALTER TABLE messungen ADD COLUMN {spalte} {typ}")
        # Erster Admin: ohne Passwort angelegt, Passwort wird beim ersten Login gesetzt
        if ADMIN_USER and not con.execute("SELECT 1 FROM benutzer WHERE admin=1").fetchone():
            con.execute(
                "INSERT OR IGNORE INTO benutzer (username, admin, erstellt) VALUES (?, 1, ?)",
                (ADMIN_USER, jetzt()),
            )
            con.execute("UPDATE benutzer SET admin=1 WHERE username=?", (ADMIN_USER,))
            print(f"Admin-Benutzer '{ADMIN_USER}' angelegt, Passwort wird beim ersten Login festgelegt.", flush=True)
        # Jeder Benutzer gehört zu einer Fachkraft (Menü „Personen“)
        personen_zusammenfuehren(con)


def jetzt():
    return datetime.now().isoformat(timespec="seconds")


class ApiError(Exception):
    def __init__(self, msg, status=400, **extra):
        super().__init__(msg)
        self.status = status
        self.extra = extra


# ---------- Parsing / Validierung ----------

def num(value, feld, required=False, minimum=None, maximum=None):
    """Zahl lesen, Komma als Dezimaltrenner erlaubt."""
    if value is None or str(value).strip() == "":
        if required:
            raise ApiError(f"{feld} fehlt")
        return None
    try:
        n = float(str(value).strip().replace(",", "."))
    except ValueError:
        raise ApiError(f"{feld}: '{value}' ist keine Zahl")
    if minimum is not None and n < minimum:
        raise ApiError(f"{feld} darf nicht kleiner als {minimum} sein")
    if maximum is not None and n > maximum:
        raise ApiError(f"{feld} darf nicht größer als {maximum} sein")
    return n


def text(value, feld, required=False):
    s = "" if value is None else str(value).strip()
    if required and not s:
        raise ApiError(f"{feld} fehlt")
    return s


def parse_datum(value):
    s = text(value, "Datum", required=True)
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    raise ApiError(f"Datum '{s}' nicht erkannt (erwartet TT.MM.JJJJ oder JJJJ-MM-TT)")


def runden(x, stellen=2):
    return None if x is None else round(x, stellen)


# ---------- Stammdaten ----------

def personen_zusammenfuehren(con):
    """Jeder Benutzer gehört zu genau einer Fachkraft; E-Mail und Handy liegen bei der Fachkraft.
    Läuft bei jedem Start und ändert nur, was noch nicht zusammengeführt ist."""
    spalten = {r["name"] for r in con.execute("PRAGMA table_info(benutzer)")}
    if "fachkraft_id" not in spalten:
        return
    for b in con.execute("SELECT * FROM benutzer WHERE fachkraft_id IS NULL").fetchall():
        name = b["username"]
        while con.execute("SELECT 1 FROM fachkraefte WHERE name=?", (name,)).fetchone():
            name += "_"
        fid = con.execute("INSERT INTO fachkraefte (name, handy, email) VALUES (?, '', ?)",
                          (name, b["email"] or "")).lastrowid
        con.execute("UPDATE benutzer SET fachkraft_id=? WHERE id=?", (fid, b["id"]))
    # Fehlt die E-Mail bei der Fachkraft, die des Benutzers übernehmen
    con.execute("""UPDATE fachkraefte SET email = (SELECT b.email FROM benutzer b WHERE b.fachkraft_id = fachkraefte.id)
                   WHERE email = '' AND EXISTS (SELECT 1 FROM benutzer b WHERE b.fachkraft_id = fachkraefte.id AND b.email != '')""")
    email_spiegeln(con)


def email_spiegeln(con, fachkraft_id=None):
    """benutzer.email ist nur eine Kopie der Fachkraft-E-Mail (für Anmeldung und „Passwort vergessen“)."""
    sql = "UPDATE benutzer SET email = COALESCE((SELECT email FROM fachkraefte f WHERE f.id = benutzer.fachkraft_id), email)"
    if fachkraft_id:
        con.execute(sql + " WHERE fachkraft_id = ?", (fachkraft_id,))
    else:
        con.execute(sql + " WHERE fachkraft_id IS NOT NULL")


def list_personen(con):
    """Fachkräfte mit ihrer Anmeldung (falls vorhanden) – Grundlage des Admin-Menüs „Personen“."""
    out = []
    for r in con.execute("""SELECT f.*, b.id AS benutzer_id, b.username, b.admin, b.meister, b.letzter_login,
                                   b.pw_hash IS NOT NULL AS passwort_gesetzt, b.totp_aktiv AS zwei_faktor,
                                   b.gesperrt, b.routine
                            FROM fachkraefte f LEFT JOIN benutzer b ON b.fachkraft_id = f.id ORDER BY f.name"""):
        p = dict(r)
        p["rolle"] = ("admin" if p["admin"] else "meister" if p["meister"] else "benutzer") if p["benutzer_id"] else ""
        p["passwort_gesetzt"] = bool(p["passwort_gesetzt"])
        out.append(p)
    status = unterweisung_status(con)
    for p in out:
        p.update(status.get(p["id"], {}))
    return out


def save_person(con, data, id_=None, ich=None):
    """Fachkraft speichern; mit Benutzername auch die Anmeldung anlegen/ändern, ohne sie entfernen."""
    email = pruefe_email(data.get("email"))
    fid = save_fachkraft(con, {**data, "email": email}, id_)
    username = text(data.get("username"), "Benutzername")
    b = con.execute("SELECT * FROM benutzer WHERE fachkraft_id=?", (fid,)).fetchone()
    if username:
        save_benutzer(con, {"username": username, "email": email, "rolle": data.get("rolle") or "benutzer",
                            "fachkraft_id": fid, "routine": data.get("routine")}, b["id"] if b else None)
    elif b:
        anmeldung_entfernen(con, b, ich)
    return fid


def anmeldung_entfernen(con, b, ich):
    if ich and b["id"] == ich["id"]:
        raise ApiError("Du kannst deine eigene Anmeldung nicht entfernen")
    if b["admin"] and anzahl_admins(con, b["id"]) == 0:
        raise ApiError("Es muss mindestens ein Administrator bleiben")
    con.execute("DELETE FROM benutzer WHERE id=?", (b["id"],))


def list_fachkraefte(con):
    return [dict(r) for r in con.execute("SELECT * FROM fachkraefte ORDER BY name")]


def save_fachkraft(con, data, id_=None):
    werte = (
        text(data.get("name"), "Name", required=True),
        text(data.get("handy"), "Handynummer"),
        text(data.get("email"), "E-Mail"),
        1 if data.get("versteckt") in (True, 1, "1", "on", "true") else 0,
    )
    try:
        if id_:
            con.execute("UPDATE fachkraefte SET name=?, handy=?, email=?, versteckt=? WHERE id=?", (*werte, id_))
        else:
            id_ = con.execute("INSERT INTO fachkraefte (name, handy, email, versteckt) VALUES (?,?,?,?)", werte).lastrowid
    except sqlite3.IntegrityError:
        raise ApiError(f"Fachkraft '{werte[0]}' gibt es bereits")
    email_spiegeln(con, id_)
    return id_


def list_kss(con):
    kss = [dict(r) for r in con.execute(
        "SELECT k.*, EXISTS(SELECT 1 FROM logos WHERE id = 'kss:' || k.id) AS hat_logo FROM kss k ORDER BY hersteller, name")]
    blaetter = list_datenblaetter(con)
    for k in kss:
        k["datenblaetter"] = [d for d in blaetter if d["kss_id"] == k["id"]]
    return kss


def save_kss(con, data, id_=None):
    werte = (
        text(data.get("name"), "Name", required=True),
        text(data.get("hersteller"), "Hersteller"),
        num(data.get("refraktometer_faktor"), "Refraktometerwert", required=True, minimum=0.01),
    )
    kmin = num(data.get("konz_min"), "Sollkonzentration von", minimum=0, maximum=KONZ_MAX)
    kmax = num(data.get("konz_max"), "Sollkonzentration bis", minimum=0, maximum=KONZ_MAX)
    pmin = num(data.get("ph_min"), "pH von", minimum=0, maximum=14)
    pmax = num(data.get("ph_max"), "pH bis", minimum=0, maximum=14)
    for a, b, was in ((kmin, kmax, "Sollkonzentration"), (pmin, pmax, "pH-Sollbereich")):
        if (a is None) != (b is None):
            raise ApiError(f"{was}: bitte „von“ und „bis“ angeben (oder beide leer lassen)")
        if a is not None and a >= b:
            raise ApiError(f"{was}: „von“ muss kleiner als „bis“ sein")
    werte += (kmin, kmax, pmin, pmax)
    if id_:
        con.execute("UPDATE kss SET name=?, hersteller=?, refraktometer_faktor=?, konz_min=?, konz_max=?, ph_min=?, "
                    "ph_max=? WHERE id=?", (*werte, id_))
    else:
        id_ = con.execute("INSERT INTO kss (name, hersteller, refraktometer_faktor, konz_min, konz_max, ph_min, ph_max) "
                          "VALUES (?,?,?,?,?,?,?)", werte).lastrowid
    return id_


ZUSATZ_EINHEITEN = ["l", "ml", "kg", "g", "Stück"]


def list_zusaetze(con):
    return [dict(r) for r in con.execute("SELECT * FROM zusaetze ORDER BY name")]


def save_zusatz(con, data, id_=None):
    einheit = text(data.get("einheit"), "Einheit") or "l"
    if einheit not in ZUSATZ_EINHEITEN:
        raise ApiError(f"Einheit '{einheit}' unbekannt. Erlaubt: {', '.join(ZUSATZ_EINHEITEN)}")
    werte = (
        text(data.get("name"), "Name", required=True),
        text(data.get("hersteller"), "Hersteller"),
        einheit,
        text(data.get("beschreibung"), "Beschreibung"),
    )
    try:
        if id_:
            con.execute("UPDATE zusaetze SET name=?, hersteller=?, einheit=?, beschreibung=? WHERE id=?", (*werte, id_))
        else:
            id_ = con.execute("INSERT INTO zusaetze (name, hersteller, einheit, beschreibung) VALUES (?,?,?,?)",
                              werte).lastrowid
    except sqlite3.IntegrityError:
        raise ApiError(f"Zusatz '{werte[0]}' gibt es bereits")
    return id_


MASCHINEN_SQL = """
SELECT m.*, f.name AS fachkraft_name, f.handy AS fachkraft_handy, f.email AS fachkraft_email,
       k.name AS kss_name, k.hersteller AS kss_hersteller, k.refraktometer_faktor,
       k.konz_min AS kss_konz_min, k.konz_max AS kss_konz_max, k.ph_min AS kss_ph_min, k.ph_max AS kss_ph_max
FROM maschinen m
LEFT JOIN fachkraefte f ON f.id = m.fachkraft_id
LEFT JOIN kss k ON k.id = m.kss_id
"""


def list_maschinen(con):
    return [dict(r) for r in con.execute(MASCHINEN_SQL + " ORDER BY m.arbeitsplatz")]


def opt_id(value):
    return int(value) if value not in (None, "", "null") else None


def save_maschine(con, data, id_=None):
    werte = (
        text(data.get("name"), "Maschinenname", required=True),
        text(data.get("arbeitsplatz"), "Arbeitsplatznummer", required=True),
        text(data.get("hersteller"), "Hersteller"),
        opt_id(data.get("fachkraft_id")),
        num(data.get("tank_liter"), "Tankgröße", minimum=0),
        opt_id(data.get("kss_id")),
        1 if data.get("ausser_betrieb") in (True, 1, "1", "on", "true") else 0,
    )
    try:
        if id_:
            con.execute(
                "UPDATE maschinen SET name=?, arbeitsplatz=?, hersteller=?, fachkraft_id=?, tank_liter=?, kss_id=?, "
                "ausser_betrieb=? WHERE id=?",
                (*werte, id_),
            )
        else:
            id_ = con.execute(
                "INSERT INTO maschinen (name, arbeitsplatz, hersteller, fachkraft_id, tank_liter, kss_id, ausser_betrieb) "
                "VALUES (?,?,?,?,?,?,?)",
                werte,
            ).lastrowid
    except sqlite3.IntegrityError:
        raise ApiError(f"Arbeitsplatznummer '{werte[1]}' ist bereits vergeben")
    return id_


# ---------- Messungen ----------

def de(x):
    return f"{x:g}".replace(".", ",")


def datum_de(iso):
    return ".".join(reversed(iso.split("-")))


def grenzen_fuer(m):
    """Grenzen, die für eine Messung gelten: Sollwerte des KSS zum Messzeitpunkt, sonst die allgemeinen.
    Ampel bei KSS-Sollwerten: grün im Sollbereich, gelb bis 1,5 Prozentpunkte darunter bzw. 1 darüber, sonst rot
    (wie die allgemeine Ampel 6,5–9 % mit Rot unter 5 und ab 10)."""
    kmin, kmax = m.get("soll_konz_min"), m.get("soll_konz_max")
    if kmin is not None and kmax is not None:
        ampel = {"rot_unter": max(0.0, round(kmin - 1.5, 2)), "gelb_unter": kmin, "gruen_bis": kmax,
                 "rot_ab": round(kmax + 1, 2)}
    else:
        ampel = KONZ_AMPEL
    pmin, pmax = m.get("soll_ph_min"), m.get("soll_ph_max")
    return {"nitrit": NITRIT_GRENZE, "ph_min": pmin if pmin is not None else PH_MIN,
            "ph_max": pmax if pmax is not None else PH_MAX, "ampel": ampel}


def konz_ampel(konz, g):
    a = g["ampel"]
    if konz is None:
        return None
    if konz < a["rot_unter"] or konz >= a["rot_ab"]:
        return "rot"
    if konz < a["gelb_unter"] or konz > a["gruen_bis"]:
        return "gelb"
    return "gruen"


def bewertung(m):
    """Warnungen zu einer Messung als Liste von Texten."""
    w = []
    g = grenzen_fuer(m)
    if m.get("nitrit") is not None and m["nitrit"] >= NITRIT_GRENZE:
        w.append(f"Nitrit {de(m['nitrit'])} mg/l ≥ {de(NITRIT_GRENZE)} mg/l")
    if m.get("ph") is not None and not (g["ph_min"] <= m["ph"] <= g["ph_max"]):
        w.append(f"pH {de(m['ph'])} außerhalb {de(g['ph_min'])}–{de(g['ph_max'])}")
    if m.get("sicht"):
        w.append(f"Sichtprüfung: {m['sicht']}")
    if m.get("messmittel_warnung"):
        w.append(f"Messmittel: {m['messmittel_warnung']}")
    if m.get("wasser_nitrat") is not None and m["wasser_nitrat"] > NITRAT_GRENZE:
        w.append(f"Nitrat im Ansetzwasser {de(m['wasser_nitrat'])} mg/l > {de(NITRAT_GRENZE)} mg/l")
    if m.get("optik") is not None and m["optik"] <= 1:
        w.append(f"Optik {m['optik']} von 5 Sternen")
    k, a = m.get("konzentration"), g["ampel"]
    if k is not None and k < a["rot_unter"]:
        w.append(f"Konzentration {de(k)} % unter {de(a['rot_unter'])} %")
    elif k is not None and k >= a["rot_ab"]:
        w.append(f"Konzentration {de(k)} % ≥ {de(a['rot_ab'])} %")
    return w


def save_messung(con, data, maschine=None, erfasst_von="", massnahme_pflicht=False):
    if maschine is None:
        mid = opt_id(data.get("maschine_id"))
        if not mid:
            raise ApiError("Maschine fehlt")
        row = con.execute(MASCHINEN_SQL + " WHERE m.id=?", (mid,)).fetchone()
        if not row:
            raise ApiError("Maschine nicht gefunden")
        maschine = dict(row)

    grund = text(data.get("grund"), "Grund der Messung", required=True)
    if grund not in GRUENDE:
        raise ApiError(f"Grund '{grund}' unbekannt. Erlaubt: {', '.join(GRUENDE)}")

    faktor = num(data.get("refraktometer_faktor"), "Refraktometerwert") or maschine.get("refraktometer_faktor")
    if not faktor:
        raise ApiError(f"Maschine {maschine['arbeitsplatz']} hat kein KSS mit Refraktometerwert zugeordnet")
    # Plausibilität: Refraktometerwerte liegen bei etwa 0,8–2. Ein Wert wie 6 oder 7,8 heißt fast immer,
    # dass beim Import Spalten vertauscht sind (so geschehen beim ersten Import der Altdaten).
    if not (FAKTOR_MIN <= faktor <= FAKTOR_MAX):
        raise ApiError(f"Refraktometerwert {de(faktor)} ist unplausibel (erwartet {de(FAKTOR_MIN)}–{de(FAKTOR_MAX)}). "
                       "Sind die Spalten „Konzentration gemessen“ und „Refraktometerwert“ vertauscht?")

    brix = num(data.get("brix"), "Konzentration gemessen", required=True, minimum=0, maximum=100)
    if brix * faktor > KONZ_MAX:
        raise ApiError(f"Errechnete Konzentration {de(round(brix * faktor, 2))} % ist unplausibel "
                       f"(über {de(KONZ_MAX)} %). Bitte Messwert und Refraktometerwert prüfen.")
    optik = num(data.get("optik"), "Optische Kontrolle", minimum=0, maximum=5)

    zusatz, zusatz_menge, zusatz_einheit = "", None, ""
    zid = opt_id(data.get("zusatz_id"))
    if zid:
        z = con.execute("SELECT * FROM zusaetze WHERE id=?", (zid,)).fetchone()
        if not z:
            raise ApiError("Zusatz nicht gefunden")
        zusatz, zusatz_einheit = z["name"], z["einheit"]
        zusatz_menge = num(data.get("zusatz_menge"), "Menge des Zusatzes", required=True)
        if zusatz_menge <= 0:
            raise ApiError("Menge des Zusatzes muss größer als 0 sein")

    sicht = data.get("sicht") or []
    if isinstance(sicht, str):
        sicht = [s.strip() for s in sicht.split(",") if s.strip()]
    unbekannt = [s for s in sicht if s not in SICHT_MERKMALE]
    if unbekannt:
        raise ApiError(f"Sichtprüfung: '{unbekannt[0]}' unbekannt")
    wasser = grund in GRUENDE_WASSER
    m = {
        "maschine_id": maschine["id"],
        "datum": parse_datum(data.get("datum")),
        "fachkraft": text(data.get("fachkraft"), "Ausführende Fachkraft", required=True),
        "grund": grund,
        "brix": brix,
        "refraktometer_faktor": faktor,
        "konzentration": round(brix * faktor, 2),
        "nitrit": num(data.get("nitrit"), "Nitrit", minimum=0),
        "ph": num(data.get("ph"), "pH", minimum=0, maximum=14),
        "wasserhaerte": num(data.get("wasserhaerte"), "Wasserhärte", minimum=0),
        "optik": None if optik is None else int(round(optik)),
        "zusatz": zusatz,
        "zusatz_menge": zusatz_menge,
        "zusatz_einheit": zusatz_einheit,
        "bemerkung": text(data.get("bemerkung"), "Bemerkung"),
        "kss_name": text(data.get("kss_name"), "KSS") or " ".join(
            x for x in (maschine.get("kss_hersteller"), maschine.get("kss_name")) if x
        ),
        "erstellt": jetzt(),
        "erfasst_von": erfasst_von,
        "sicht": ", ".join(s for s in SICHT_MERKMALE if s in sicht),
        # Nitrat im Ansetzwasser wird seit 1.31.3 nicht mehr erfasst (entfällt 2027 aus der Richtlinie);
        # alte Werte bleiben erhalten, der CSV-Import übernimmt sie weiterhin
        "wasser_nitrat": num(data.get("wasser_nitrat"), "Nitrat im Ansetzwasser", minimum=0, maximum=1000)
        if wasser and not massnahme_pflicht else None,
        "wasser_nitrit": num(data.get("wasser_nitrit"), "Nitrit im Ansetzwasser", minimum=0, maximum=1000) if wasser else None,
        # Sollwerte des KSS zum Messzeitpunkt festhalten, damit spätere Änderungen alte Bewertungen nicht verändern
        "soll_konz_min": maschine.get("kss_konz_min"),
        "soll_konz_max": maschine.get("kss_konz_max"),
        "soll_ph_min": maschine.get("kss_ph_min"),
        "soll_ph_max": maschine.get("kss_ph_max"),
        **messmittel_fuer_messung(con, data.get("messmittel_ids")),
    }
    # Nur in der App erfasste Abweichungen verlangen eine Maßnahme (nicht der Import alter Daten)
    m["massnahme_pflicht"] = int(bool(massnahme_pflicht and bewertung(m)))
    cols = ", ".join(m)
    cur = con.execute(f"INSERT INTO messungen ({cols}) VALUES ({', '.join('?' * len(m))})", tuple(m.values()))
    m["id"] = cur.lastrowid
    return m


def darf_alles_sehen(b):
    """Admins und Meister sehen alle Maschinen, Messungen und Berichte."""
    return bool(b["admin"] or b["meister"])


# Datenschutz (DSGVO): Handy und E-Mail anderer Personen nur für Admins und Meister.
# Normale Benutzer bekommen Fachkräfte nur mit Namen und die zuständige Fachkraft einer
# freigeschalteten Maschine über /api/maschinen/<id>/kontakt.
KONTAKT_FELDER = {
    "fachkraefte": ("handy", "email"),
    "maschinen": ("fachkraft_handy", "fachkraft_email"),
    "messungen": ("zustaendig_handy", "zustaendig_email"),
}


def ohne_kontakte(res, liste):
    felder = KONTAKT_FELDER.get(res, ())
    return [{k: v for k, v in x.items() if k not in felder} for x in liste]


def zwei_faktor_pflicht(b):
    """Admins und Meister sehen alle Daten und Kontakte: für sie ist die Zwei-Faktor-Anmeldung Pflicht."""
    return darf_alles_sehen(b)


def rolle(b):
    return "admin" if b["admin"] else "meister" if b["meister"] else "benutzer"


def sichtbare_maschinen(con, ich):
    """None = alle (Admin, Meister), sonst die Menge der freigeschalteten Maschinen-IDs (gelten bis zum Abmelden)."""
    if darf_alles_sehen(ich):
        return None
    return {r[0] for r in con.execute("SELECT maschine_id FROM freigaben WHERE benutzer_id=?", (ich["id"],))}


def freischalten(con, ich, maschine_id):
    """Maschine für den Benutzer sichtbar machen; „tag“ hält nur fest, wann."""
    if darf_alles_sehen(ich):
        return
    if not con.execute("SELECT 1 FROM freigaben WHERE benutzer_id=? AND maschine_id=?", (ich["id"], maschine_id)).fetchone():
        con.execute("INSERT INTO freigaben VALUES (?,?,?)", (ich["id"], maschine_id, date.today().isoformat()))


def list_messungen(con, q):
    sql = """
    SELECT me.*, ma.name AS maschine_name, ma.arbeitsplatz, ma.tank_liter,
           f.name AS zustaendig_name, f.handy AS zustaendig_handy, f.email AS zustaendig_email
    FROM messungen me
    JOIN maschinen ma ON ma.id = me.maschine_id
    LEFT JOIN fachkraefte f ON f.id = ma.fachkraft_id
    WHERE 1=1
    """
    args = []
    if q.get("maschine_id"):
        sql += " AND me.maschine_id = ?"
        args.append(int(q["maschine_id"]))
    if q.get("von"):
        sql += " AND me.datum >= ?"
        args.append(q["von"])
    if q.get("bis"):
        sql += " AND me.datum <= ?"
        args.append(q["bis"])
    if q.get("nur_ids") is not None:
        ids = sorted(q["nur_ids"]) or [0]
        sql += f" AND me.maschine_id IN ({','.join('?' * len(ids))})"
        args.extend(ids)
    if q.get("jahr"):
        sql += " AND me.datum LIKE ?"
        args.append(f"{int(q['jahr']):04d}-%")
    if not q.get("mit_storniert"):
        sql += " AND me.storniert IS NULL"
    sql += " ORDER BY me.datum DESC, me.id DESC"
    if q.get("limit"):
        sql += " LIMIT ?"
        args.append(int(q["limit"]))
    out = []
    for r in con.execute(sql, args):
        d = dict(r)
        d["warnungen"] = bewertung(d)
        d["grenzen"] = grenzen_fuer(d)
        d["konz_ampel"] = konz_ampel(d["konzentration"], d["grenzen"])
        out.append(d)
    massnahmen_anhaengen(con, out)
    return out


def massnahmen_anhaengen(con, messungen):
    """Je Messung: massnahmen (Liste), massnahme_status (offen/pruefung/wirksam/unwirksam/None), massnahme_text."""
    ids = [m["id"] for m in messungen]
    nach_messung = {}
    for i in range(0, len(ids), 500):
        teil = ids[i:i + 500]
        for r in con.execute(f"SELECT * FROM massnahmen WHERE messung_id IN ({','.join('?' * len(teil))}) ORDER BY id",
                             teil):
            nach_messung.setdefault(r["messung_id"], []).append(dict(r))
    for m in messungen:
        liste = nach_messung.get(m["id"], [])
        m["massnahmen"] = liste
        m["massnahme_text"] = "; ".join(x["massnahme"] for x in liste)
        if m.get("storniert"):
            status = None
        elif liste:
            status = {None: "pruefung", 1: "wirksam", 0: "unwirksam"}[liste[-1]["wirksam"]]
        else:
            status = "offen" if m.get("massnahme_pflicht") and m["warnungen"] else None
        m["massnahme_status"] = status


# ---------- Protokoll, Maßnahmen, Stornieren, Prüfstatus (ISO 9001) ----------

def stamm_text(d):
    """Kurzbeschreibung eines Stammdatensatzes fürs Protokoll (ohne Passwörter o. Ä.)."""
    felder = ("arbeitsplatz", "bezeichnung", "art", "seriennummer", "intervall_monate", "ablauf", "name", "hersteller", "username", "rolle", "refraktometer_faktor", "ausser_betrieb",
              "versteckt", "kss_id", "fachkraft_id", "tank_liter", "einheit")
    return ", ".join(f"{k}={d[k]}" for k in felder if d.get(k) not in (None, ""))[:1000]


def protokolliere(con, wer, aktion, objekt="", objekt_id=None, text=""):
    con.execute("INSERT INTO protokoll (zeit, benutzer, aktion, objekt, objekt_id, text) VALUES (?,?,?,?,?,?)",
                (jetzt(), wer, aktion, objekt, objekt_id, str(text)[:2000]))


def messung_kurz(m, con=None):
    teile = [f"{datum_de(m['datum'])}"]
    if con is not None:
        ma = con.execute("SELECT arbeitsplatz, name FROM maschinen WHERE id=?", (m["maschine_id"],)).fetchone()
        if ma:
            teile.append(f"{ma['arbeitsplatz']} {ma['name']}")
    teile.append(f"Konz. {de(m['konzentration'])} %")
    if m.get("nitrit") is not None:
        teile.append(f"Nitrit {de(m['nitrit'])}")
    if m.get("ph") is not None:
        teile.append(f"pH {de(m['ph'])}")
    teile.append(f"Fachkraft {m['fachkraft']}")
    return ", ".join(teile)


def list_protokoll(con, q):
    sql, args = "SELECT * FROM protokoll WHERE 1=1", []
    if q.get("objekt"):
        sql += " AND objekt=?"
        args.append(q["objekt"])
    if q.get("objekt_id"):
        sql += " AND objekt_id=?"
        args.append(int(q["objekt_id"]))
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(min(int(q.get("limit") or 500), 5000))
    return [dict(r) for r in con.execute(sql, args)]


def messung_pruefen_sichtbar(con, ich, messung_id):
    me = con.execute("SELECT * FROM messungen WHERE id=?", (messung_id,)).fetchone()
    if not me:
        raise ApiError("Messung nicht gefunden", 404)
    ids = sichtbare_maschinen(con, ich)
    if ids is not None and me["maschine_id"] not in ids:
        raise ApiError("Diese Maschine ist für dich nicht freigeschaltet", 403)
    return me


def massnahme_erfassen(con, ich, messung_id, data):
    me = messung_pruefen_sichtbar(con, ich, messung_id)
    if me["storniert"]:
        raise ApiError("Die Messung ist storniert")
    auswahl = data.get("massnahmen") or []
    if not isinstance(auswahl, list) or len(auswahl) > 20:
        raise ApiError("Ungültige Auswahl")
    teile = [re.sub(r"\s+", " ", str(a)).strip()[:200] for a in auswahl if str(a).strip()]
    frei = text(data.get("text"), "Beschreibung")[:1000]
    if frei:
        teile.append(frei)
    if not teile:
        raise ApiError("Bitte mindestens eine Maßnahme auswählen oder beschreiben")
    massnahme = "; ".join(teile)
    wer = ich["username"]
    mid = con.execute("INSERT INTO massnahmen (messung_id, zeit, benutzer, massnahme) VALUES (?,?,?,?)",
                      (messung_id, jetzt(), wer, massnahme)).lastrowid
    protokolliere(con, wer, "Maßnahme erfasst", "messung", messung_id, massnahme)
    return mid


def wirksamkeit_pruefen(con, neu):
    """Offene Maßnahmen früherer Messungen derselben Maschine mit der neuen Messung bewerten."""
    offen = [r["id"] for r in con.execute(
        """SELECT ma.id FROM massnahmen ma JOIN messungen me ON me.id = ma.messung_id
           WHERE me.maschine_id=? AND me.storniert IS NULL AND ma.wirksam IS NULL AND me.id != ?
             AND me.datum <= ?""", (neu["maschine_id"], neu["id"], neu["datum"]))]
    if not offen:
        return
    w = bewertung(neu)
    ergebnis = f"Nachmessung vom {datum_de(neu['datum'])}: " + ("ohne Abweichung" if not w else "; ".join(w))
    for mid in offen:
        con.execute("UPDATE massnahmen SET wirksam=?, pruef_messung_id=?, geprueft=?, ergebnis=? WHERE id=?",
                    (0 if w else 1, neu["id"], jetzt(), ergebnis, mid))
        messung_id = con.execute("SELECT messung_id FROM massnahmen WHERE id=?", (mid,)).fetchone()[0]
        protokolliere(con, "System", "Wirksamkeit geprüft: " + ("nicht wirksam" if w else "wirksam"),
                      "messung", messung_id, ergebnis)


def messung_stornieren(con, ich, messung_id, data):
    me = con.execute("SELECT * FROM messungen WHERE id=?", (messung_id,)).fetchone()
    if not me:
        raise ApiError("Messung nicht gefunden", 404)
    if me["storniert"]:
        raise ApiError("Die Messung ist bereits storniert")
    grund = text(data.get("grund"), "Grund", required=True)[:500]
    if len(grund) < 5:
        raise ApiError("Bitte einen aussagekräftigen Grund angeben")
    con.execute("UPDATE messungen SET storniert=?, storno_von=?, storno_grund=? WHERE id=?",
                (jetzt(), ich["username"], grund, messung_id))
    con.execute("""UPDATE rundgang_maschinen SET status='offen', messung_id=NULL, zeit=NULL, von=NULL
                   WHERE messung_id=? AND rundgang_id IN (SELECT id FROM rundgaenge WHERE status='offen')""",
                (messung_id,))
    protokolliere(con, ich["username"], "Messung storniert", "messung", messung_id,
                  f"{grund} – war: {messung_kurz(dict(me), con)}")


def pruefstatus(con):
    e = lade_einstellungen(con)
    intervall = int(e.get("pruef_intervall") or 7)
    heute_d = date.today()
    maschinen = []
    for r in con.execute("""SELECT m.id, m.arbeitsplatz, m.name, MAX(me.datum) AS letzte
                            FROM maschinen m LEFT JOIN messungen me ON me.maschine_id = m.id AND me.storniert IS NULL
                            WHERE m.ausser_betrieb = 0 GROUP BY m.id ORDER BY m.arbeitsplatz"""):
        tage = (heute_d - date.fromisoformat(r["letzte"])).days if r["letzte"] else None
        maschinen.append({**dict(r), "tage": tage, "ueberfaellig": tage is None or tage > intervall})
    abweichungen = [
        {k: m[k] for k in ("id", "datum", "arbeitsplatz", "maschine_name", "maschine_id", "fachkraft", "warnungen",
                           "massnahme_status", "massnahmen")}
        for m in list_messungen(con, {}) if m["massnahme_status"] in ("offen", "unwirksam", "pruefung")
    ]
    personen = {r["id"]: r["name"] for r in con.execute(
        """SELECT f.id, f.name FROM fachkraefte f LEFT JOIN benutzer b ON b.fachkraft_id = f.id
           WHERE f.versteckt = 0 AND COALESCE(b.gesperrt, 0) = 0""")}
    unterweisungen = [{"id": fid, "name": personen[fid], **u} for fid, u in unterweisung_status(con).items()
                      if fid in personen and u["unterweisung_status"] != "ok"]
    return {
        "messmittel": [{k: m[k] for k in ("id", "bezeichnung", "art", "status", "status_text")}
                       for m in list_messmittel(con) if m["status"] in ("faellig", "bald")],
        "unterweisungen": sorted(unterweisungen, key=lambda u: (u["unterweisung_letzte"] or "", u["name"])),
        "unterweisung_intervall": int(e.get("unterweisung_intervall") or 12),
        "personen": len(personen),
        "intervall": intervall,
        "aktiv": len(maschinen),
        "ueberfaellig": sorted((m for m in maschinen if m["ueberfaellig"]),
                               key=lambda m: -(m["tage"] if m["tage"] is not None else 10 ** 6)),
        "abweichungen": abweichungen,
    }


def erinnerung_text(st):
    """Text der wöchentlichen Erinnerung oder None, wenn nichts zu tun ist."""
    zeilen = []
    if st["ueberfaellig"]:
        zeilen += [f"Überfällige Prüfungen (Intervall {st['intervall']} Tage):"]
        zeilen += [f"  • {m['arbeitsplatz']} {m['name']}: "
                   + (f"letzte Messung vor {m['tage']} Tagen ({datum_de(m['letzte'])})" if m["letzte"] else "noch nie gemessen")
                   for m in st["ueberfaellig"]]
        zeilen.append("")
    texte = {"offen": "Maßnahme fehlt", "unwirksam": "Maßnahme nicht wirksam", "pruefung": "Wirksamkeit noch offen"}
    for status in ("offen", "unwirksam", "pruefung"):
        liste = [a for a in st["abweichungen"] if a["massnahme_status"] == status]
        if liste:
            zeilen.append(f"{texte[status]}:")
            zeilen += [f"  • {datum_de(a['datum'])} {a['arbeitsplatz']} {a['maschine_name']}: {'; '.join(a['warnungen'])}"
                       for a in liste]
            zeilen.append("")
    mm = st.get("messmittel") or []
    if mm:
        zeilen.append("Messmittel:")
        zeilen += [f"  • {m['bezeichnung']} ({m['art']}): {m['status_text']}" for m in mm]
        zeilen.append("")
    uw = st.get("unterweisungen") or []
    if uw:
        zeilen.append(f"Unterweisung fällig (alle {st['unterweisung_intervall']} Monate):")
        zeilen += [f"  • {u['name']}: " + (f"letzte am {datum_de(u['unterweisung_letzte'])}, fällig am "
                                          f"{datum_de(u['unterweisung_faellig_am'])}" if u["unterweisung_letzte"]
                                          else "noch keine Unterweisung erfasst") for u in uw]
        zeilen.append("")
    if not zeilen:
        return None
    return ("Hallo,\n\nhier die wöchentliche Übersicht der KSS-Prüfungen.\n\n" + "\n".join(zeilen)
            + (f"\nZur App: {PUBLIC_URL}/#verlauf\n" if PUBLIC_URL else "")
            + "\nDiese Mail wurde von der KSS-App verschickt.\n")


def erinnerung_senden(immer=False):
    """Erinnerung an den Verwalter. immer=True (Test-Knopf) schickt auch, wenn alles erledigt ist."""
    with db() as con:
        st = pruefstatus(con)
        an = empfaenger_liste(lade_einstellungen(con))
    if not an:
        return "Kein Verwalter der Dokumente eingetragen"
    if not auth.mail_eingerichtet():
        return "E-Mail-Versand ist nicht eingerichtet"
    text_ = erinnerung_text(st)
    if not text_ and not immer:
        print("Erinnerung: nichts überfällig, keine Mail", flush=True)
        return None
    text_ = text_ or "Hallo,\n\nalle Maschinen sind geprüft, es gibt keine offenen Abweichungen.\n"
    n = len(st["ueberfaellig"]) + len(st["abweichungen"])
    auth.sende_mail(an, f"[KSS-App] Wöchentliche Übersicht: {n} offene Punkte" if n else "[KSS-App] Wöchentliche Übersicht",
                    text_)
    print(f"Erinnerung an {', '.join(an)} versendet ({n} offene Punkte)", flush=True)
    return None


def erinnerung_zeitplan_starten():
    def schleife():
        while True:
            time.sleep(60)
            try:
                with db() as con:
                    e = lade_einstellungen(con)
                tag, zeit = e.get("erinnerung_wochentag", ""), e.get("erinnerung_zeit") or "07:00"
                jetzt_dt = datetime.now()
                heute_s = jetzt_dt.date().isoformat()
                if tag == "" or jetzt_dt.weekday() != int(tag) or jetzt_dt.strftime("%H:%M") < zeit \
                        or e.get("erinnerung_gesendet") == heute_s:
                    continue
                with db() as con:  # zuerst merken, damit ein Fehler nicht jede Minute neu mailt
                    con.execute("INSERT OR REPLACE INTO einstellungen VALUES ('erinnerung_gesendet', ?)", (heute_s,))
                fehler = erinnerung_senden()
                if fehler:
                    print(f"Erinnerung nicht versendet: {fehler}", flush=True)
            except Exception as err:  # noqa: BLE001 – der Zeitplan darf nie sterben
                print(f"Erinnerung: {err!r}", flush=True)

    threading.Thread(target=schleife, name="erinnerung", daemon=True).start()


# ---------- Messmittel, Unterweisungen, Jahresfreigabe (ISO 9001 7.1.5, 7.2, 7.5; GefStoffV § 14) ----------

def plus_monate(d, n):
    m = d.month - 1 + n
    j, m = d.year + m // 12, m % 12 + 1
    return date(j, m, min(d.day, calendar.monthrange(j, m)[1]))


def messmittel_status(m, tag):
    """status: ok | bald | faellig | aus, dazu ein kurzer Text."""
    if m["ausser_betrieb"]:
        return {"status": "aus", "status_text": "außer Betrieb"}
    heute_s = tag.isoformat()
    probleme = []
    if m["ablauf"] and m["ablauf"] < heute_s:
        probleme.append(f"abgelaufen seit {datum_de(m['ablauf'])}")
    if m["letztes_ergebnis"] == "nicht in Ordnung":
        probleme.append("letzte Prüfung nicht in Ordnung")
    if m["intervall_monate"]:
        if not m["letzte_pruefung"]:
            probleme.append("noch nie geprüft")
        elif m["naechste_pruefung"] < heute_s:
            probleme.append(f"Prüfung seit {datum_de(m['naechste_pruefung'])} überfällig")
    if probleme:
        return {"status": "faellig", "status_text": ", ".join(probleme)}
    grenze = (tag + timedelta(days=VORWARN_TAGE)).isoformat()
    bald = []
    if m["ablauf"] and m["ablauf"] <= grenze:
        bald.append(f"läuft am {datum_de(m['ablauf'])} ab")
    if m["naechste_pruefung"] and m["naechste_pruefung"] <= grenze:
        bald.append(f"Prüfung fällig am {datum_de(m['naechste_pruefung'])}")
    if bald:
        return {"status": "bald", "status_text": ", ".join(bald)}
    if m["naechste_pruefung"]:
        return {"status": "ok", "status_text": f"geprüft, nächste Prüfung {datum_de(m['naechste_pruefung'])}"}
    return {"status": "ok", "status_text": "in Ordnung"}


def list_messmittel(con):
    heute_d = date.today()
    pruefungen = {}
    for r in con.execute("SELECT * FROM messmittel_pruefungen ORDER BY datum DESC, id DESC"):
        pruefungen.setdefault(r["messmittel_id"], []).append(dict(r))
    out = []
    for r in con.execute("SELECT * FROM messmittel ORDER BY ausser_betrieb, art, bezeichnung"):
        m = dict(r)
        liste = pruefungen.get(m["id"], [])
        letzte = liste[0] if liste else None
        m["pruefungen"] = liste[:20]
        m["letzte_pruefung"] = letzte["datum"] if letzte else None
        m["letztes_ergebnis"] = letzte["ergebnis"] if letzte else None
        m["naechste_pruefung"] = (plus_monate(date.fromisoformat(letzte["datum"]), m["intervall_monate"]).isoformat()
                                  if letzte and m["intervall_monate"] else None)
        m.update(messmittel_status(m, heute_d))
        out.append(m)
    return out


def save_messmittel(con, data, id_=None):
    art = text(data.get("art"), "Art", required=True)
    if art not in MESSMITTEL_ARTEN:
        raise ApiError(f"Art '{art}' unbekannt")
    intervall = num(data.get("intervall_monate"), "Prüfintervall", minimum=1, maximum=120)
    ablauf = text(data.get("ablauf"), "Haltbar bis")
    werte = (
        text(data.get("bezeichnung"), "Bezeichnung", required=True)[:80],
        art,
        text(data.get("seriennummer"), "Seriennummer")[:80],
        None if intervall is None else int(intervall),
        parse_datum(ablauf) if ablauf else None,
        text(data.get("bemerkung"), "Bemerkung")[:500],
        1 if data.get("ausser_betrieb") in (True, 1, "1", "on", "true") else 0,
    )
    try:
        if id_:
            con.execute("UPDATE messmittel SET bezeichnung=?, art=?, seriennummer=?, intervall_monate=?, ablauf=?, "
                        "bemerkung=?, ausser_betrieb=? WHERE id=?", (*werte, id_))
        else:
            id_ = con.execute("INSERT INTO messmittel (bezeichnung, art, seriennummer, intervall_monate, ablauf, "
                              "bemerkung, ausser_betrieb) VALUES (?,?,?,?,?,?,?)", werte).lastrowid
    except sqlite3.IntegrityError:
        raise ApiError(f"Messmittel '{werte[0]}' gibt es bereits")
    return id_


def messmittel_pruefung_erfassen(con, ich, id_, data):
    mm = con.execute("SELECT * FROM messmittel WHERE id=?", (id_,)).fetchone()
    if not mm:
        raise ApiError("Messmittel nicht gefunden", 404)
    art = text(data.get("art"), "Art der Prüfung", required=True)
    ergebnis = text(data.get("ergebnis"), "Ergebnis", required=True)
    if art not in MM_PRUEFARTEN or ergebnis not in MM_ERGEBNISSE:
        raise ApiError("Ungültige Art oder ungültiges Ergebnis")
    datum = parse_datum(data.get("datum"))
    if datum > date.today().isoformat():
        raise ApiError("Das Prüfdatum liegt in der Zukunft")
    bemerkung = text(data.get("bemerkung"), "Bemerkung")[:500]
    con.execute("INSERT INTO messmittel_pruefungen (messmittel_id, datum, art, ergebnis, bemerkung, von, erfasst) "
                "VALUES (?,?,?,?,?,?,?)", (id_, datum, art, ergebnis, bemerkung, ich["username"], jetzt()))
    protokolliere(con, ich["username"], "Messmittel geprüft", "messmittel", id_,
                  f"{mm['bezeichnung']}: {art} am {datum_de(datum)} – {ergebnis}" + (f" ({bemerkung})" if bemerkung else ""))


def messmittel_fuer_messung(con, ids_roh):
    """Spalten messmittel (Text), messmittel_ids (,1,3,) und messmittel_warnung für eine neue Messung."""
    if isinstance(ids_roh, str):
        ids_roh = [x for x in ids_roh.split(",") if x.strip()]
    if not ids_roh:
        return {"messmittel": "", "messmittel_ids": "", "messmittel_warnung": ""}
    try:
        ids = sorted({int(x) for x in ids_roh})
    except (TypeError, ValueError):
        raise ApiError("Ungültiges Messmittel")
    alle = {m["id"]: m for m in list_messmittel(con)}
    gewaehlt = []
    for i in ids:
        mm = alle.get(i)
        if not mm:
            raise ApiError("Messmittel nicht gefunden")
        if mm["ausser_betrieb"]:
            raise ApiError(f"Messmittel {mm['bezeichnung']} ist außer Betrieb")
        gewaehlt.append(mm)
    return {
        "messmittel": "; ".join(mm["bezeichnung"] + (f" (Nr. {mm['seriennummer']})" if mm["seriennummer"] else "")
                                for mm in gewaehlt),
        "messmittel_ids": "," + ",".join(map(str, ids)) + ",",
        "messmittel_warnung": "; ".join(f"{mm['bezeichnung']} {mm['status_text']}" for mm in gewaehlt
                                        if mm["status"] == "faellig"),
    }


def unterweisung_status(con):
    """Je Fachkraft-ID: unterweisung_letzte, unterweisung_faellig_am, unterweisung_status (ok/bald/faellig/fehlt)."""
    monate = int(lade_einstellungen(con).get("unterweisung_intervall") or 12)
    heute_d = date.today()
    grenze = (heute_d + timedelta(days=VORWARN_TAGE)).isoformat()
    letzte = {r[0]: r[1] for r in con.execute(
        "SELECT fachkraft_id, MAX(datum) FROM unterweisungen WHERE fachkraft_id IS NOT NULL GROUP BY fachkraft_id")}
    out = {}
    for (fid,) in con.execute("SELECT id FROM fachkraefte"):
        d = letzte.get(fid)
        faellig_am = plus_monate(date.fromisoformat(d), monate).isoformat() if d else None
        status = ("fehlt" if not d else "faellig" if faellig_am < heute_d.isoformat()
                  else "bald" if faellig_am <= grenze else "ok")
        out[fid] = {"unterweisung_letzte": d, "unterweisung_faellig_am": faellig_am, "unterweisung_status": status}
    return out


def unterweisung_erfassen(con, ich, data):
    ids = data.get("fachkraft_ids") or []
    if not isinstance(ids, list) or not ids:
        raise ApiError("Bitte mindestens eine Person auswählen")
    datum = parse_datum(data.get("datum"))
    if datum > date.today().isoformat():
        raise ApiError("Das Datum liegt in der Zukunft")
    thema = text(data.get("thema"), "Thema", required=True)[:300]
    von = text(data.get("unterwiesen_von"), "Unterwiesen von")[:120]
    namen = []
    for fid in ids:
        f = con.execute("SELECT id, name FROM fachkraefte WHERE id=?", (opt_id(fid),)).fetchone()
        if not f:
            raise ApiError("Person nicht gefunden")
        con.execute("INSERT INTO unterweisungen (fachkraft_id, name, datum, thema, unterwiesen_von, erfasst_von, erfasst) "
                    "VALUES (?,?,?,?,?,?,?)", (f["id"], f["name"], datum, thema, von, ich["username"], jetzt()))
        namen.append(f["name"])
    protokolliere(con, ich["username"], "Unterweisung erfasst", "personen", None,
                  f"{datum_de(datum)}, {thema}" + (f", durch {von}" if von else "") + f": {', '.join(namen)}")
    return len(namen)


def list_unterweisungen(con, fachkraft_id=None):
    sql, args = "SELECT * FROM unterweisungen", []
    if fachkraft_id:
        sql += " WHERE fachkraft_id=?"
        args.append(fachkraft_id)
    return [dict(r) for r in con.execute(sql + " ORDER BY datum DESC, id DESC LIMIT 500", args)]


def freigabe_uebersicht(con):
    jahre_aufbewahren = int(lade_einstellungen(con).get("aufbewahrung_jahre") or 10)
    jahre = sorted({int(r[0]) for r in con.execute("SELECT DISTINCT substr(datum, 1, 4) FROM messungen "
                                                   "WHERE storniert IS NULL")}, reverse=True)
    freigaben = {}
    for r in con.execute("SELECT id, jahr, zeit, benutzer, kommentar, messungen, offene, sha256 "
                         "FROM berichtsfreigaben ORDER BY id DESC"):
        freigaben.setdefault(r["jahr"], []).append(dict(r))
    out = []
    for j in jahre:
        ms = list_messungen(con, {"jahr": j})
        liste = freigaben.get(j, [])
        geaendert = False
        if liste:
            z = liste[0]["zeit"]
            geaendert = bool(
                con.execute("SELECT 1 FROM messungen WHERE datum LIKE ? AND (erstellt > ? OR storniert > ?) LIMIT 1",
                            (f"{j}-%", z, z)).fetchone()
                or con.execute("""SELECT 1 FROM massnahmen ma JOIN messungen me ON me.id = ma.messung_id
                                  WHERE me.datum LIKE ? AND (ma.zeit > ? OR ma.geprueft > ?) LIMIT 1""",
                               (f"{j}-%", z, z)).fetchone())
        out.append({"jahr": j, "messungen": len(ms),
                    "offene": sum(1 for m in ms if m["massnahme_status"] in ("offen", "unwirksam")),
                    "freigaben": liste, "geaendert": geaendert, "laeuft": j >= date.today().year,
                    "aufbewahren_bis": f"{j + jahre_aufbewahren}-12-31"})
    return {"aufbewahrung_jahre": jahre_aufbewahren, "jahre": out}


def bericht_freigeben(con, ich, data):
    try:
        jahr = int(data.get("jahr"))
    except (TypeError, ValueError):
        raise ApiError("Jahr fehlt")
    if data.get("geprueft") is not True:
        raise ApiError("Bitte bestätigen, dass der Jahresbericht geprüft wurde")
    ms = list_messungen(con, {"jahr": jahr})
    if not ms:
        raise ApiError(f"Für {jahr} gibt es keine Messungen")
    xlsx = bericht_xlsx(con, jahr)
    pdf = bericht_pdf(xlsx)
    if not pdf:
        raise ApiError("Das PDF konnte nicht erstellt werden", 500)
    sha = hashlib.sha256(pdf).hexdigest()
    offene = sum(1 for m in ms if m["massnahme_status"] in ("offen", "unwirksam"))
    kommentar = text(data.get("kommentar"), "Kommentar")[:1000]
    fid = con.execute("INSERT INTO berichtsfreigaben (jahr, zeit, benutzer, kommentar, messungen, offene, sha256, pdf, xlsx) "
                      "VALUES (?,?,?,?,?,?,?,?,?)",
                      (jahr, jetzt(), ich["username"], kommentar, len(ms), offene, sha, pdf, xlsx)).lastrowid
    protokolliere(con, ich["username"], "Jahresbericht freigegeben", "bericht", jahr,
                  f"{len(ms)} Messungen, {offene} offene Abweichungen, SHA-256 {sha}"
                  + (f" – {kommentar}" if kommentar else ""))
    return fid


# ---------- Wöchentlicher Routine-Rundgang ----------

def darf_routine(b):
    return bool(b["admin"] or b["routine"])


def aktiver_rundgang(con):
    return con.execute("SELECT * FROM rundgaenge WHERE status='offen' ORDER BY id DESC LIMIT 1").fetchone()


def rundgang_info(con, rg):
    zeilen = []
    for r in con.execute("""SELECT rm.*, ma.arbeitsplatz, ma.name, me.konzentration, me.datum AS messdatum
                            FROM rundgang_maschinen rm JOIN maschinen ma ON ma.id = rm.maschine_id
                            LEFT JOIN messungen me ON me.id = rm.messung_id
                            WHERE rm.rundgang_id=? ORDER BY ma.arbeitsplatz""", (rg["id"],)):
        z = dict(r)
        if z["messung_id"]:
            m = list_messungen(con, {"maschine_id": z["maschine_id"], "mit_storniert": 1, "limit": 50})
            m = next((x for x in m if x["id"] == z["messung_id"]), None)
            z["warnungen"] = m["warnungen"] if m else []
            z["konz_ampel"] = m["konz_ampel"] if m else None
        zeilen.append(z)
    zaehl = {s: sum(1 for z in zeilen if z["status"] == s) for s in ("offen", "gemessen", "ausgelassen")}
    return {**dict(rg), "maschinen": zeilen, **zaehl, "gesamt": len(zeilen)}


def rundgang_starten(con, ich):
    rg = aktiver_rundgang(con)
    if rg:
        raise ApiError(f"Es läuft bereits ein Rundgang (gestartet {datum_de(rg['gestartet'][:10])} "
                       f"{rg['gestartet'][11:16]} von {rg['gestartet_von']})")
    ids = [r[0] for r in con.execute("SELECT id FROM maschinen WHERE ausser_betrieb = 0")]
    if not ids:
        raise ApiError("Keine Maschine in Betrieb")
    rid = con.execute("INSERT INTO rundgaenge (gestartet, gestartet_von) VALUES (?,?)",
                      (jetzt(), ich["username"])).lastrowid
    con.executemany("INSERT INTO rundgang_maschinen (rundgang_id, maschine_id) VALUES (?,?)", [(rid, i) for i in ids])
    protokolliere(con, ich["username"], "Routine-Rundgang gestartet", "rundgang", rid, f"{len(ids)} Maschinen")
    return rid


def rundgang_pruefen(con, rid):
    rg = aktiver_rundgang(con)
    if not rg or rg["id"] != rid:
        raise ApiError("Dieser Rundgang ist nicht mehr offen. Bitte neu laden.", 409)
    return rg


def rundgang_maschine(con, rid, maschine_id):
    rm = con.execute("SELECT rm.*, ma.arbeitsplatz FROM rundgang_maschinen rm JOIN maschinen ma ON ma.id = rm.maschine_id "
                     "WHERE rm.rundgang_id=? AND rm.maschine_id=?", (rid, maschine_id)).fetchone()
    if not rm:
        raise ApiError("Die Maschine gehört nicht zu diesem Rundgang")
    return rm


def rundgang_auslassen(con, ich, rid, data):
    rundgang_pruefen(con, rid)
    rm = rundgang_maschine(con, rid, opt_id(data.get("maschine_id")))
    if rm["status"] != "offen":
        raise ApiError("Die Maschine ist in diesem Rundgang schon erledigt")
    grund = text(data.get("grund"), "Grund", required=True)[:300]
    con.execute("UPDATE rundgang_maschinen SET status='ausgelassen', grund=?, zeit=?, von=? WHERE rundgang_id=? AND maschine_id=?",
                (grund, jetzt(), ich["username"], rid, rm["maschine_id"]))
    protokolliere(con, ich["username"], "Rundgang: Maschine ausgelassen", "rundgang", rid, f"{rm['arbeitsplatz']}: {grund}")


def rundgang_zuruecknehmen(con, ich, rid, data):
    rundgang_pruefen(con, rid)
    rm = rundgang_maschine(con, rid, opt_id(data.get("maschine_id")))
    if rm["status"] != "ausgelassen":
        raise ApiError("Nur ausgelassene Maschinen lassen sich zurücknehmen")
    con.execute("UPDATE rundgang_maschinen SET status='offen', grund='', zeit=NULL, von=NULL WHERE rundgang_id=? AND maschine_id=?",
                (rid, rm["maschine_id"]))
    protokolliere(con, ich["username"], "Rundgang: Auslassen zurückgenommen", "rundgang", rid, rm["arbeitsplatz"])


def rundgang_beenden(con, ich, rid, abbrechen=False):
    rg = rundgang_pruefen(con, rid)
    offen = con.execute("SELECT COUNT(*) FROM rundgang_maschinen WHERE rundgang_id=? AND status='offen'", (rid,)).fetchone()[0]
    if offen and not abbrechen:
        raise ApiError(f"Noch {offen} Maschinen offen – bitte messen oder auslassen")
    status = "abgebrochen" if abbrechen else "abgeschlossen"
    con.execute("UPDATE rundgaenge SET status=?, beendet=?, beendet_von=? WHERE id=?", (status, jetzt(), ich["username"], rid))
    protokolliere(con, ich["username"], f"Routine-Rundgang {status}", "rundgang", rid,
                  f"gestartet {datum_de(rg['gestartet'][:10])} von {rg['gestartet_von']}")


def list_rundgaenge(con, anzahl=10):
    out = []
    for r in con.execute("SELECT * FROM rundgaenge WHERE status != 'offen' ORDER BY id DESC LIMIT ?", (anzahl,)):
        d = dict(r)
        for s in ("gemessen", "ausgelassen"):
            d[s] = con.execute("SELECT COUNT(*) FROM rundgang_maschinen WHERE rundgang_id=? AND status=?", (r["id"], s)).fetchone()[0]
        out.append(d)
    return out


def rundgang_statistik(con, rid):
    """Text der Statistik-Mail für einen abgeschlossenen Rundgang."""
    rg = con.execute("SELECT * FROM rundgaenge WHERE id=?", (rid,)).fetchone()
    info = rundgang_info(con, rg)
    gemessen = [z for z in info["maschinen"] if z["status"] == "gemessen"]
    ausgelassen = [z for z in info["maschinen"] if z["status"] == "ausgelassen"]
    messungen = {m["id"]: m for m in list_messungen(con, {"jahr": int(rg["gestartet"][:4])})}
    messungen.update({m["id"]: m for m in list_messungen(con, {"jahr": int((rg["beendet"] or rg["gestartet"])[:4])})})
    ms = [messungen[z["messung_id"]] for z in gemessen if z["messung_id"] in messungen]
    kw = date.fromisoformat(rg["gestartet"][:10]).isocalendar()[1]

    def zeit(t):
        return f"{datum_de(t[:10])} {t[11:16]}" if t else "–"

    z = [f"Routine-Rundgang KW {kw} abgeschlossen", "",
         f"Gestartet:      {zeit(rg['gestartet'])} von {rg['gestartet_von']}",
         f"Abgeschlossen:  {zeit(rg['beendet'])} von {rg['beendet_von']}",
         f"Gemessen:       {len(gemessen)} von {info['gesamt']} Maschinen" + (f", {len(ausgelassen)} ausgelassen" if ausgelassen else ""),
         ""]
    if ausgelassen:
        z.append("Ausgelassen:")
        z += [f"  • {a['arbeitsplatz']} {a['name']}: {a['grund']} ({a['von']})" for a in ausgelassen]
        z.append("")
    if ms:
        konz = [m["konzentration"] for m in ms]
        ampel = {s: sum(1 for m in ms if m["konz_ampel"] == s) for s in ("gruen", "gelb", "rot")}
        z.append(f"Konzentration:  Ø {de(round(sum(konz) / len(konz), 2))} %, {de(min(konz))}–{de(max(konz))} %  "
                 f"(grün {ampel['gruen']}, gelb {ampel['gelb']}, rot {ampel['rot']})")
        nitrit = [m for m in ms if m["nitrit"] is not None]
        if nitrit:
            hoch = max(nitrit, key=lambda m: m["nitrit"])
            z.append(f"Nitrit:         Ø {de(round(sum(m['nitrit'] for m in nitrit) / len(nitrit), 1))} mg/l, "
                     f"höchster Wert {de(hoch['nitrit'])} mg/l ({hoch['arbeitsplatz']})")
        ph = [m["ph"] for m in ms if m["ph"] is not None]
        if ph:
            z.append(f"pH:             {de(min(ph))}–{de(max(ph))}")
        z.append("")
        auff = [m for m in ms if m["warnungen"]]
        z.append(f"Auffälligkeiten: {len(auff)}" + ("" if auff else " – alles in Ordnung"))
        for m in auff:
            mass = m["massnahme_text"] or "Maßnahme noch nicht erfasst"
            z.append(f"  • {m['arbeitsplatz']} {m['maschine_name']}: {'; '.join(m['warnungen'])}")
            z.append(f"      Maßnahme: {mass}")
        z.append("")
        # Veränderung gegenüber der vorherigen Messung derselben Maschine
        sprung = []
        for m in ms:
            vor = con.execute("""SELECT konzentration FROM messungen WHERE maschine_id=? AND storniert IS NULL
                                 AND (datum < ? OR (datum = ? AND id < ?)) ORDER BY datum DESC, id DESC LIMIT 1""",
                              (m["maschine_id"], m["datum"], m["datum"], m["id"])).fetchone()
            if vor and abs(m["konzentration"] - vor[0]) >= 1.5:
                sprung.append(f"  • {m['arbeitsplatz']}: {de(vor[0])} → {de(m['konzentration'])} %")
        if sprung:
            z.append("Deutliche Veränderung der Konzentration zur Vormessung (≥ 1,5 Prozentpunkte):")
            z += sprung
            z.append("")
    z += [f"Zur App: {PUBLIC_URL}/#verlauf" if PUBLIC_URL else "", "", "Diese Mail wurde von der KSS-App verschickt."]
    return f"[KSS-App] Routine-Rundgang KW {kw}: {len(gemessen)} gemessen, " \
           f"{sum(1 for m in ms if m['warnungen'])} auffällig", "\n".join(z)


def rundgang_mails(rid):
    """Nach dem Abschluss im Hintergrund: Jahreshistorie jeder gemessenen Maschine als PDF an den Verwalter,
    Statistik an Meister und Verwalter."""
    ergebnis = []
    try:
        with db() as con:
            rg = con.execute("SELECT * FROM rundgaenge WHERE id=?", (rid,)).fetchone()
            e = lade_einstellungen(con)
            verwalter = empfaenger_liste(e)
            meister = [r[0] for r in con.execute(
                "SELECT email FROM benutzer WHERE meister=1 AND gesperrt=0 AND email != ''")]
            gemessen = con.execute("""SELECT rm.maschine_id, ma.arbeitsplatz, ma.name, me.datum
                                      FROM rundgang_maschinen rm JOIN maschinen ma ON ma.id = rm.maschine_id
                                      JOIN messungen me ON me.id = rm.messung_id
                                      WHERE rm.rundgang_id=? AND rm.status='gemessen' ORDER BY ma.arbeitsplatz""",
                                   (rid,)).fetchall()
            berichte = [(g, bericht_xlsx(con, int(g["datum"][:4]), g["maschine_id"])) for g in gemessen]
            betreff, statistik = rundgang_statistik(con, rid)
        if not auth.mail_eingerichtet():
            ergebnis.append("E-Mail-Versand nicht eingerichtet")
        else:
            if verwalter and berichte:
                anhaenge = []
                for g, xlsx in berichte:
                    pdf = bericht_pdf(xlsx)
                    name = f"KSS_{g['arbeitsplatz']}_{g['datum'][:4]}"
                    anhaenge.append((name + ".pdf", pdf, "application/pdf") if pdf else (name + ".xlsx", xlsx, XLSX_MIME))
                kw = date.fromisoformat(rg["gestartet"][:10]).isocalendar()[1]
                auth.sende_mail(verwalter, f"[KSS-App] Routine-Rundgang KW {kw}: Jahreshistorien ({len(anhaenge)} Maschinen)",
                                f"Hallo,\n\nim Anhang die Jahreshistorie jeder im Routine-Rundgang KW {kw} gemessenen "
                                f"Maschine ({len(anhaenge)} Dateien). Die Auswertung kommt in einer eigenen Mail.\n\n"
                                "Diese Mail wurde von der KSS-App verschickt.\n", anhaenge)
                ergebnis.append(f"{len(anhaenge)} Berichte an {', '.join(verwalter)}")
            an = list(dict.fromkeys([*verwalter, *meister]))
            if an:
                auth.sende_mail(an, betreff, statistik)
                ergebnis.append(f"Statistik an {', '.join(an)}")
    except Exception as err:  # noqa: BLE001
        print(f"FEHLER beim Versand der Rundgang-Mails: {err!r}", flush=True)
        ergebnis.append(f"Fehler: {err}")
    text_ = "; ".join(ergebnis)
    print(f"Rundgang {rid}: {text_}", flush=True)
    with db() as con:
        con.execute("UPDATE rundgaenge SET mail_status=? WHERE id=?", (text_[:1000], rid))
        protokolliere(con, "System", "Rundgang-Mails", "rundgang", rid, text_)


CSV_SPALTEN = [
    ("datum", "Datum"),
    ("arbeitsplatz", "Arbeitsplatz"),
    ("maschine_name", "Maschine"),
    ("kss_name", "KSS"),
    ("fachkraft", "Ausführende Fachkraft"),
    ("grund", "Grund"),
    ("brix", "Konzentration gemessen (Refraktometer)"),
    ("refraktometer_faktor", "Refraktometerwert"),
    ("konzentration", "Konzentration errechnet (%)"),
    ("nitrit", "Nitrit (mg/l)"),
    ("ph", "pH"),
    ("wasserhaerte", "Wasserhärte (°dH)"),
    ("optik", "Optische Kontrolle (0-5)"),
    ("zusatz", "Zusatz"),
    ("zusatz_menge", "Zusatz Menge"),
    ("zusatz_einheit", "Zusatz Einheit"),
    ("messmittel", "Messmittel"),
    ("sicht", "Sichtprüfung"),
    ("wasser_nitrat", "Nitrat Ansetzwasser (mg/l)"),
    ("wasser_nitrit", "Nitrit Ansetzwasser (mg/l)"),
    ("bemerkung", "Bemerkung"),
    ("warnungen", "Warnungen"),
    ("massnahme_text", "Maßnahme"),
]


def to_csv(messungen):
    buf = io.StringIO()
    buf.write("﻿")  # BOM, damit Excel Umlaute korrekt anzeigt
    w = csv.writer(buf, delimiter=";")
    w.writerow([titel for _, titel in CSV_SPALTEN])
    for m in messungen:
        zeile = []
        for key, _ in CSV_SPALTEN:
            v = m.get(key)
            if key == "datum":
                v = date.fromisoformat(v).strftime("%d.%m.%Y")
            elif key == "warnungen":
                v = " | ".join(v)
            elif isinstance(v, float):
                v = f"{v:g}".replace(".", ",")
            zeile.append("" if v is None else v)
        w.writerow(zeile)
    return buf.getvalue()


# ---------- Import ----------

# Spaltennamen (klein, ohne Sonderzeichen) -> internes Feld
IMPORT_ALIASE = {
    "datum": "datum", "datumdermessung": "datum", "date": "datum",
    "arbeitsplatz": "arbeitsplatz", "arbeitsplatznummer": "arbeitsplatz", "arbeitsplatznr": "arbeitsplatz",
    "maschine": "maschine", "maschinenname": "maschine",
    "fachkraft": "fachkraft", "ausfuhrendefachkraft": "fachkraft", "ausfuehrendefachkraft": "fachkraft",
    "prufer": "fachkraft", "pruefer": "fachkraft",
    "grund": "grund", "grunddermessung": "grund",
    "konzentrationgemessen": "brix", "konzentrationgemessenrefraktometer": "brix", "brix": "brix",
    "gemessenekonzentration": "brix",  # Kopfzeile der alten Excel-Protokolle
    # „errechnete Konzentration“ wird bewusst nicht übernommen, die App rechnet selbst
    "refraktometer": "brix", "messwert": "brix",
    "refraktometerwert": "refraktometer_faktor", "faktor": "refraktometer_faktor",
    "nitrit": "nitrit", "nitritmgl": "nitrit",
    "ph": "ph", "phwert": "ph",
    "wasserharte": "wasserhaerte", "wasserhaerte": "wasserhaerte", "wasserhartedh": "wasserhaerte",
    "wasserhaertedh": "wasserhaerte",
    "optik": "optik", "optischekontrolle": "optik", "optischekontrolle05": "optik", "sterne": "optik",
    "bemerkung": "bemerkung", "kommentar": "bemerkung",
    "kss": "kss_name",
    "sichtprufung": "sicht",
    "nitratansetzwassermgl": "wasser_nitrat", "nitratansetzwasser": "wasser_nitrat",
    "nitritansetzwassermgl": "wasser_nitrit", "nitritansetzwasser": "wasser_nitrit",
}


def norm_header(h):
    h = h.strip().lower()
    h = h.replace("ä", "a").replace("ö", "o").replace("ü", "u").replace("ß", "ss")
    return re.sub(r"[^a-z0-9]", "", h)


def norm_grund(s):
    s = (s or "").strip().lower()
    if not s or "routine" in s or "woch" in s:
        return GRUENDE[0]
    if "wasser" in s or "auffüll" in s or "auffull" in s:
        return GRUENDE[1]
    if "teil" in s:
        return "Teilaustausch"
    if "reinig" in s:
        return "Systemreinigung"
    if "nachmess" in s:
        return "Nachmessung"
    if "neu" in s:
        return GRUENDE[2]
    return s


def import_csv(con, inhalt, dry_run=False, erfasst_von=""):
    inhalt = inhalt.lstrip("﻿")
    kopfzeile = inhalt.split("\n", 1)[0]
    trenner = max(";,\t", key=kopfzeile.count)
    reader = csv.reader(io.StringIO(inhalt), delimiter=trenner)
    try:
        kopf = next(reader)
    except StopIteration:
        raise ApiError("Datei ist leer")
    felder = [IMPORT_ALIASE.get(norm_header(h)) for h in kopf]
    if "datum" not in felder or "brix" not in felder:
        raise ApiError("Pflichtspalten fehlen: mindestens 'Datum' und 'Konzentration gemessen' "
                       "sowie 'Arbeitsplatz' oder 'Maschine'")
    if "arbeitsplatz" not in felder and "maschine" not in felder:
        raise ApiError("Spalte 'Arbeitsplatz' oder 'Maschine' fehlt")

    maschinen = list_maschinen(con)
    nach_ap = {m["arbeitsplatz"].strip().lower(): m for m in maschinen}
    nach_name = {m["name"].strip().lower(): m for m in maschinen}

    ok, fehler = 0, []
    for nr, zeile in enumerate(reader, start=2):
        if not any(c.strip() for c in zeile):
            continue
        data = {f: zeile[i] for i, f in enumerate(felder) if f and i < len(zeile)}
        try:
            schluessel_ap = (data.get("arbeitsplatz") or "").strip().lower()
            schluessel_name = (data.get("maschine") or "").strip().lower()
            maschine = nach_ap.get(schluessel_ap) or nach_name.get(schluessel_name)
            if not maschine:
                raise ApiError(f"Maschine '{data.get('arbeitsplatz') or data.get('maschine')}' nicht angelegt")
            data["grund"] = norm_grund(data.get("grund"))
            data["fachkraft"] = data.get("fachkraft") or "Import"
            save_messung(con, data, maschine, erfasst_von)
            ok += 1
        except ApiError as e:
            fehler.append({"zeile": nr, "fehler": str(e)})
    if dry_run:
        con.rollback()
    return {"importiert": ok, "fehler": fehler, "probelauf": dry_run}


def backup(con):
    return {
        "version": 1,
        "exportiert": datetime.now().isoformat(timespec="seconds"),
        "fachkraefte": list_fachkraefte(con),
        "kss": list_kss(con),
        "zusaetze": list_zusaetze(con),
        "maschinen": [dict(r) for r in con.execute("SELECT * FROM maschinen")],
        "messungen": [dict(r) for r in con.execute("SELECT * FROM messungen")],
        "massnahmen": [dict(r) for r in con.execute("SELECT * FROM massnahmen")],
        "protokoll": [dict(r) for r in con.execute("SELECT * FROM protokoll")],
        "messmittel": [dict(r) for r in con.execute("SELECT * FROM messmittel")],
        "messmittel_pruefungen": [dict(r) for r in con.execute("SELECT * FROM messmittel_pruefungen")],
        "unterweisungen": [dict(r) for r in con.execute("SELECT * FROM unterweisungen")],
        "berichtsfreigaben": [dict(r) for r in con.execute(
            "SELECT id, jahr, zeit, benutzer, kommentar, messungen, offene, sha256 FROM berichtsfreigaben")],
    }


# ---------- Einstellungen, Logos, Excel-Bericht ----------

LOGO_MAX = 2 * 1024 * 1024
LOGO_TYPEN = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg"}


def lade_einstellungen(con):
    e = dict(EINSTELLUNGEN_STANDARD)
    e.update({r["schluessel"]: r["wert"] for r in con.execute("SELECT * FROM einstellungen")})
    return e


def empfaenger_liste(e):
    return [a.strip() for a in re.split(r"[,;\s]+", e.get("bericht_empfaenger", "")) if a.strip()]


def bemerkungen_liste(con):
    r = con.execute("SELECT wert FROM einstellungen WHERE schluessel='bemerkungen'").fetchone()
    return json.loads(r["wert"]) if r else list(BEMERKUNGEN)


def save_bemerkungen(con, data):
    liste = data.get("bemerkungen")
    if not isinstance(liste, list):
        raise ApiError("Bemerkungen fehlen")
    eindeutig = []
    for b in liste:
        b = re.sub(r"\s+", " ", str(b)).strip()
        if len(b) > 200:
            raise ApiError(f"Bemerkung zu lang (max. 200 Zeichen): '{b[:40]}…'")
        if b and b not in eindeutig:
            eindeutig.append(b)
    if len(eindeutig) > 50:
        raise ApiError("Höchstens 50 Standardbemerkungen")
    con.execute("INSERT OR REPLACE INTO einstellungen VALUES ('bemerkungen', ?)",
                (json.dumps(eindeutig, ensure_ascii=False),))
    return eindeutig


def save_einstellungen(con, data):
    werte = {
        "firma_name": text(data.get("firma_name"), "Firmenname"),
        "firma_anschrift": text(data.get("firma_anschrift"), "Anschrift"),
        "bericht_empfaenger": text(data.get("bericht_empfaenger"), "Empfänger"),
        "feedback_empfaenger": text(data.get("feedback_empfaenger"), "Empfänger für Meldungen"),
    }
    for adresse in empfaenger_liste(werte):
        if not EMAIL_RE.match(adresse):
            raise ApiError(f"Empfänger: '{adresse}' ist keine gültige E-Mail-Adresse")
    for adresse in empfaenger_liste({"bericht_empfaenger": werte["feedback_empfaenger"]}):
        if not EMAIL_RE.match(adresse):
            raise ApiError(f"Empfänger für Meldungen: '{adresse}' ist keine gültige E-Mail-Adresse")
    alt = lade_einstellungen(con)
    intervall = str(data.get("pruef_intervall", alt["pruef_intervall"]) or "").strip()
    if not intervall.isdigit() or not 1 <= int(intervall) <= 90:
        raise ApiError("Prüfintervall: 1 bis 90 Tage")
    werte["pruef_intervall"] = intervall
    for schluessel, name, hoechst in (("unterweisung_intervall", "Unterweisung alle … Monate", 36),
                                      ("aufbewahrung_jahre", "Aufbewahrung in Jahren", 50)):
        w = str(data.get(schluessel, alt[schluessel]) or "").strip()
        if not w.isdigit() or not 1 <= int(w) <= hoechst:
            raise ApiError(f"{name}: 1 bis {hoechst}")
        werte[schluessel] = w
    tag = str(data.get("erinnerung_wochentag", alt["erinnerung_wochentag"]) or "").strip()
    if tag not in ("", *map(str, range(7))):
        raise ApiError("Unbekannter Wochentag")
    werte["erinnerung_wochentag"] = tag
    try:
        _, werte["erinnerung_zeit"], _ = sicherung.pruefe_einstellungen(
            "/", data.get("erinnerung_zeit", alt["erinnerung_zeit"]) or "07:00", 1)
    except ValueError:
        raise ApiError("Uhrzeit der Erinnerung: bitte als HH:MM angeben")
    if "smtp_host" in data:
        werte.update(mail_werte(data, alt))
    try:
        werte["backup_ziel"], werte["backup_zeit"], werte["backup_tage"] = sicherung.pruefe_einstellungen(
            data.get("backup_ziel", alt["backup_ziel"]), data.get("backup_zeit", alt["backup_zeit"]),
            data.get("backup_tage", alt["backup_tage"]))
    except ValueError as e:
        raise ApiError(str(e))
    for k, v in werte.items():
        con.execute("INSERT OR REPLACE INTO einstellungen VALUES (?, ?)", (k, v))


# ---------- Mailserver (statt .env) ----------
# Das Passwort liegt verschlüsselt in der Datenbank, der Schlüssel als eigene Datei neben ihr. Backups enthalten
# nur die Datenbank – wer ein Backup hat, kann das Mail-Passwort also nicht lesen (nach Wiederherstellung auf
# einem neuen Server das Passwort einmal neu eingeben).

SMTP_TLS = {"starttls": "STARTTLS", "ssl": "SSL/TLS", "none": "keine"}
_fernet_cache = []


def _fernet():
    if not _fernet_cache:
        from cryptography.fernet import Fernet
        pfad = DB_PATH.parent / "geheim.key"
        if not pfad.exists():
            fd = os.open(pfad, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        _fernet_cache.append(Fernet(pfad.read_bytes().strip()))
    return _fernet_cache[0]


def mail_aus_einstellungen(e, passwort=None):
    """Mail-Konfiguration aus den Einstellungen oder None, wenn dort kein Server steht (dann gilt die .env)."""
    if not e.get("smtp_host"):
        return None
    if passwort is None:
        passwort = ""
        if e.get("smtp_passwort"):
            try:
                passwort = _fernet().decrypt(e["smtp_passwort"].encode()).decode()
            except Exception:  # noqa: BLE001 – z. B. Schlüsseldatei fehlt nach Wiederherstellung
                print("Mail-Passwort kann nicht entschlüsselt werden – bitte in den Einstellungen neu eingeben",
                      flush=True)
    return {
        "host": e["smtp_host"],
        "port": int(e.get("smtp_port") or 587),
        "user": e.get("smtp_user", ""),
        "passwort": passwort,
        "absender": e.get("smtp_absender") or e.get("smtp_user", ""),
        "tls": e.get("smtp_tls") or "starttls",
    }


def mail_quelle():
    with db() as con:
        return mail_aus_einstellungen(lade_einstellungen(con))


auth.MAIL_QUELLE = mail_quelle


def mail_werte(data, alt):
    """Geprüfte smtp_*-Werte aus dem Formular. Server leer = alles leeren (.env gilt wieder)."""
    host = text(data.get("smtp_host"), "Mailserver").strip()
    if not host:
        return {k: "" for k in ("smtp_host", "smtp_port", "smtp_user", "smtp_absender", "smtp_tls", "smtp_passwort")}
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise ApiError("Mailserver: bitte nur den Namen angeben, z. B. smtp.strato.de")
    port = str(data.get("smtp_port") or "").strip() or "587"
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ApiError("Port: bitte eine Zahl angeben, z. B. 587")
    tls = data.get("smtp_tls") or "starttls"
    if tls not in SMTP_TLS:
        raise ApiError("Unbekannte Verschlüsselung")
    user = text(data.get("smtp_user"), "Benutzer").strip()
    absender = text(data.get("smtp_absender"), "Absender").strip()
    if absender and not EMAIL_RE.match(re.sub(r"^.*<(.+)>\s*$", r"\1", absender)):
        raise ApiError("Absender: bitte eine E-Mail-Adresse angeben")
    if not absender and not EMAIL_RE.match(user):
        raise ApiError("Bitte einen Absender (E-Mail-Adresse) angeben")
    neu = data.get("smtp_passwort") or ""
    if neu:
        passwort = _fernet().encrypt(neu.encode()).decode()
    else:
        passwort = alt.get("smtp_passwort", "") if alt.get("smtp_user") == user or not alt.get("smtp_user") else ""
    if user and not passwort:
        raise ApiError("Bitte das Passwort für den Mailserver eingeben")
    return {"smtp_host": host, "smtp_port": port, "smtp_user": user, "smtp_absender": absender, "smtp_tls": tls,
            "smtp_passwort": passwort}


def mail_test(con, data):
    alt = lade_einstellungen(con)
    werte = mail_werte(data, alt)
    if not werte["smtp_host"]:
        c = auth.env_mail_config()
        if not c["host"]:
            raise ApiError("Kein Mailserver eingetragen")
    else:
        c = mail_aus_einstellungen(werte, data.get("smtp_passwort") or None)
    fehler = auth.mail_verbindung_testen(c)
    if fehler:
        raise ApiError(fehler, 502)
    return {"ok": True, "server": f"{c['host']}:{c['port']}"}


# ---------- Tägliches Backup ----------

def backup_exporte(con):
    """Lesbare Zusatzdateien im Backup (die Datenbank selbst kommt immer mit)."""
    return {
        "messungen.csv": to_csv(list_messungen(con, {})).encode("utf-8"),
        "daten.json": json.dumps(backup(con), ensure_ascii=False, indent=1, default=str).encode("utf-8"),
    }


def backup_ausfuehren(anlass):
    with db() as con:
        e = lade_einstellungen(con)
    try:
        erg = sicherung.sichern(DB_PATH, e["backup_ziel"], e["backup_tage"], backup_exporte)
    except Exception as err:
        with db() as con:
            con.execute("INSERT OR REPLACE INTO einstellungen VALUES ('backup_fehler', ?)",
                        (f"{datetime.now().strftime('%d.%m.%Y %H:%M')}: {err}",))
        raise
    erg.update(zeit=datetime.now().isoformat(timespec="seconds"), anlass=anlass)
    with db() as con:
        for k, v in (("backup_tag", date.today().isoformat()), ("backup_fehler", ""),
                     ("backup_letztes", json.dumps(erg, ensure_ascii=False))):
            con.execute("INSERT OR REPLACE INTO einstellungen VALUES (?, ?)", (k, v))
    print(f"Backup erstellt ({anlass}): {e['backup_ziel']}/{erg['datei']} ({erg['groesse']} Bytes)"
          + (f", {len(erg['geloescht'])} alte gelöscht" if erg["geloescht"] else ""), flush=True)
    return erg


def backup_status(e):
    return {
        **sicherung.ziel_status(e["backup_ziel"]),
        "letztes": json.loads(e["backup_letztes"]) if e.get("backup_letztes") else None,
        "fehler": e.get("backup_fehler") or None,
    }


def backup_fehler_melden(fehler):
    """Nach dem letzten Fehlversuch des Tages den Verwalter informieren."""
    with db() as con:
        an = empfaenger_liste(lade_einstellungen(con))
    if not an or not auth.mail_eingerichtet():
        return
    try:
        auth.sende_mail(an, "[KSS-App] Tägliches Backup fehlgeschlagen",
                        f"Das tägliche Backup der KSS-App konnte heute nicht erstellt werden.\n\nFehler: {fehler}\n\n"
                        "Bitte das Backup-Ziel prüfen (Admin → Einstellungen → Backup). Häufigste Ursache: "
                        "das Netzlaufwerk ist nicht gemountet.")
    except Exception as err:  # noqa: BLE001
        print(f"FEHLER beim Versand der Backup-Warnung: {err!r}", flush=True)


def backup_zeitplan_starten():
    def lade():
        with db() as con:
            return lade_einstellungen(con)
    sicherung.starte_zeitplan(lade, lambda: backup_ausfuehren("täglich"), backup_fehler_melden)


def logo_id(art, id_):
    if art == "firma":
        return "firma"
    if art == "kss" and id_:
        return f"kss:{id_}"
    raise ApiError("Unbekanntes Logo", 404)


def save_logo(con, lid, data):
    url = text(data.get("daten"), "Bild", required=True)
    try:
        roh = base64.b64decode(url.split(",", 1)[-1], validate=True)
    except (ValueError, binascii.Error):
        raise ApiError("Bild konnte nicht gelesen werden")
    if len(roh) > LOGO_MAX:
        raise ApiError("Bild ist zu groß (maximal 2 MB)")
    mime = next((t for magic, t in LOGO_TYPEN.items() if roh.startswith(magic)), None)
    if not mime:
        raise ApiError("Bitte ein PNG- oder JPG-Bild verwenden")
    con.execute("INSERT OR REPLACE INTO logos VALUES (?,?,?)", (lid, mime, roh))


DATENBLATT_MAX = 20 * 1024 * 1024


def list_datenblaetter(con):
    return [dict(r) for r in con.execute(
        "SELECT id, kss_id, dateiname, groesse, hochgeladen, von FROM datenblaetter ORDER BY dateiname")]


def save_datenblatt(con, kss_id, dateiname, roh, von):
    if not con.execute("SELECT 1 FROM kss WHERE id=?", (kss_id,)).fetchone():
        raise ApiError("Kühlschmierstoff nicht gefunden", 404)
    if not roh.startswith(b"%PDF-"):
        raise ApiError("Bitte eine PDF-Datei verwenden")
    if len(roh) > DATENBLATT_MAX:
        raise ApiError("PDF ist zu groß (maximal 20 MB)")
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", Path(dateiname or "").name).strip() or "Datenblatt.pdf"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return con.execute(
        "INSERT INTO datenblaetter (kss_id, dateiname, groesse, hochgeladen, von, daten) VALUES (?,?,?,?,?,?)",
        (kss_id, name[:150], len(roh), jetzt(), von, roh)).lastrowid


def zeitraum_von_bis(von, bis):
    """Geprüfter Zeitraum als (von, bis) ISO-Datum, (Beschriftung, Dateinamen-Teil)."""
    von, bis = parse_datum(von), parse_datum(bis)
    if von > bis:
        raise ApiError("Das Von-Datum liegt nach dem Bis-Datum")
    return (von, bis), (f"{datum_de(von)} – {datum_de(bis)}", f"{von}_bis_{bis}")


def bericht_xlsx(con, jahr, maschine_id=None, nur_ids=None, von_bis=None, beschriftung=None):
    """Jahresbericht aller Maschinen, oder mit maschine_id nur die Jahreshistorie dieser Maschine.
    von_bis: (von, bis) statt eines ganzen Jahres. nur_ids (Nicht-Admins): nur diese Maschinen,
    ohne Übersichtsblatt."""
    maschinen = list_maschinen(con)
    q = {"von": von_bis[0], "bis": von_bis[1]} if von_bis else {"jahr": jahr}
    if nur_ids is not None:
        if maschine_id and maschine_id not in nur_ids:
            raise ApiError("Diese Maschine ist für dich nicht freigeschaltet", 403)
        maschinen = [m for m in maschinen if m["id"] in nur_ids]
        if not maschinen:
            raise ApiError("Keine Maschine freigeschaltet. QR-Etikett scannen oder eine Messung erfassen.", 403)
        q["nur_ids"] = nur_ids
    if maschine_id:
        maschinen = [m for m in maschinen if m["id"] == maschine_id]
        if not maschinen:
            raise ApiError("Maschine nicht gefunden", 404)
        q["maschine_id"] = maschine_id
    import bericht  # braucht openpyxl, siehe requirements.txt

    messungen = list_messungen(con, q)
    for m in messungen:
        zusatz = []
        if m["sicht"]:
            zusatz.append(f"Sichtprüfung: {m['sicht']}")
        if m["wasser_nitrat"] is not None or m["wasser_nitrit"] is not None:
            werte = [f"{was} {de(m[k])} mg/l" for k, was in (("wasser_nitrat", "Nitrat"), ("wasser_nitrit", "Nitrit"))
                     if m[k] is not None]
            zusatz.append("Ansetzwasser: " + ", ".join(werte))
        if zusatz:
            m["bemerkung"] = "\n".join(zusatz + ([m["bemerkung"]] if m["bemerkung"] else []))
        for x in m["massnahmen"]:
            wirk = {1: "wirksam", 0: "nicht wirksam"}.get(x["wirksam"], "Wirksamkeit offen")
            m["bemerkung"] = ((m["bemerkung"] or "") + "\n" if m["bemerkung"] else "") + f"Maßnahme: {x['massnahme']} ({wirk})"
        if m["massnahme_status"] == "offen":
            m["bemerkung"] = ((m["bemerkung"] or "") + "\n" if m["bemerkung"] else "") + "Maßnahme: noch nicht erfasst"
    logos = {r["id"]: r["daten"] for r in con.execute("SELECT id, daten FROM logos")}
    grenzen = {"nitrit": NITRIT_GRENZE, "ph_min": PH_MIN, "ph_max": PH_MAX, "ampel": KONZ_AMPEL}
    return bericht.erstelle(beschriftung or str(jahr), maschinen, messungen, lade_einstellungen(con), logos,
                            grenzen, uebersicht=not maschine_id and nur_ids is None)


def bericht_dateiname(zeitraum, maschine=None, endung="xlsx"):
    """zeitraum: Jahr oder Dateinamen-Teil eines Zeitraums („2026-03-01_bis_2026-11-30“)."""
    if not maschine:
        return f"KSS-Messungen_{zeitraum}.{endung}"
    return f"KSS-Messungen_{zeitraum}_{re.sub(r'[^A-Za-z0-9._-]+', '-', maschine['arbeitsplatz']).strip('-')}.{endung}"


def messung_empfaenger(con, m):
    """Automatischer Versand nach einer Messung nur an den Verwalter der Dokumente. Fachkräfte
    (meist ohnehin die angemeldete Person) werden bei Bedarf im Versand-Dialog ausgewählt."""
    return empfaenger_liste(lade_einstellungen(con))


PDF_SPERRE = threading.Lock()  # LibreOffice nur einmal gleichzeitig starten (Speicher)
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def qr_svg(text):
    """QR-Code als skalierbares SVG (ohne feste Größe, mit viewBox), schwarz auf transparent."""
    import segno  # siehe requirements.txt

    if not text or len(text) > 500:
        raise ApiError("Text für den QR-Code fehlt oder ist zu lang")
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", border=0, scale=1, omitsize=True,
                                     xmldecl=False, dark="#000")
    return buf.getvalue()


def bericht_pdf(xlsx):
    """PDF aus dem Excel-Bericht über LibreOffice (im Docker-Image installiert), damit es genauso
    aussieht wie die Tabelle. None, wenn LibreOffice fehlt oder die Umwandlung scheitert."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        print("PDF nicht erzeugt: LibreOffice ist nicht installiert", flush=True)
        return None
    with PDF_SPERRE, tempfile.TemporaryDirectory() as ordner:
        quelle = Path(ordner) / "bericht.xlsx"
        quelle.write_bytes(xlsx)
        lauf = subprocess.run(
            [soffice, f"-env:UserInstallation=file://{ordner}/profil", "--headless", "--norestore",
             "--convert-to", "pdf", "--outdir", ordner, str(quelle)],
            # Deutsche Einstellung, sonst schreibt LibreOffice Dezimalpunkt statt Komma
            env={**os.environ, "LC_ALL": "de_DE.UTF-8", "LANG": "de_DE.UTF-8"},
            capture_output=True, timeout=120, check=False)
        ziel = Path(ordner) / "bericht.pdf"
        if not ziel.is_file():
            print(f"PDF nicht erzeugt: {lauf.stderr.decode(errors='replace')[-300:]}", flush=True)
            return None
        return ziel.read_bytes()


def bericht_senden(anlass, maschine_id=None, empfaenger=None, jahr=None, mit_excel=True):
    """Bericht per Mail, als PDF und (mit_excel) als Excel: ohne maschine_id alle Maschinen an den
    Verwalter der Dokumente, sonst die Jahreshistorie dieser Maschine an die übergebenen Empfänger."""
    try:
        con = db()
        try:
            if empfaenger is None:
                empfaenger = empfaenger_liste(lade_einstellungen(con))
            if not empfaenger:
                return "Keine Empfänger eingetragen"
            if not auth.mail_eingerichtet():
                print("Bericht nicht versendet: E-Mail-Versand ist nicht eingerichtet", flush=True)
                return "E-Mail-Versand ist nicht eingerichtet"
            jahr = jahr or date.today().year
            maschine = None
            if maschine_id:
                maschine = dict(con.execute(MASCHINEN_SQL + " WHERE m.id=?", (maschine_id,)).fetchone())
            daten = bericht_xlsx(con, jahr, maschine_id)
            q = {"jahr": jahr, **({"maschine_id": maschine_id} if maschine_id else {})}
            anzahl = len(list_messungen(con, q))
        finally:
            con.close()
        if maschine:
            titel = f"{maschine['arbeitsplatz']} {maschine['name']}"
            betreff = f"KSS-Messungen {jahr} – {titel} – {anlass}"
            inhalt = f"die Jahreshistorie {jahr} der Maschine {titel} ({anzahl} Messungen)"
        else:
            betreff = f"KSS-Messungen {jahr} – alle Maschinen – {anlass}"
            inhalt = f"der aktuelle Stand aller KSS-Messungen {jahr} ({anzahl} Messungen)"
        dateiname = bericht_dateiname(jahr, maschine)
        anhaenge = [(dateiname, daten, XLSX_MIME)] if mit_excel else []
        pdf = bericht_pdf(daten)
        if pdf:
            anhaenge.append((dateiname[:-5] + ".pdf", pdf, "application/pdf"))
        elif not mit_excel:
            return "PDF konnte nicht erzeugt werden"
        auth.sende_mail(
            empfaenger, betreff,
            f"Hallo,\n\nim Anhang {inhalt}.\nAnlass: {anlass}\n\n"
            f"Diese Mail wurde von der KSS-App verschickt.\n",
            anhaenge,
        )
        print(f"Bericht an {', '.join(empfaenger)} versendet ({betreff})", flush=True)
        return None
    except Exception as e:  # noqa: BLE001
        print(f"FEHLER beim Versand des Berichts: {e!r}", flush=True)
        return f"Versand fehlgeschlagen: {e}"


def bericht_im_hintergrund(anlass, maschine_id=None, empfaenger=None, jahr=None):
    threading.Thread(target=bericht_senden, args=(anlass, maschine_id, empfaenger, jahr), daemon=True).start()


# ---------- Benutzer und Anmeldung ----------

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{2,40}$")
login_bremse = auth.Bremse()
reset_bremse = auth.Bremse(max_versuche=5, fenster_s=60 * 60)
feedback_bremse = auth.Bremse(max_versuche=10, fenster_s=60 * 60)

FEEDBACK_ARTEN = {"fehler": "Fehlermeldung", "wunsch": "Verbesserungsvorschlag"}


def feedback_senden(con, ich, data, browser):
    """Fehlermeldung oder Verbesserungsvorschlag per Mail an die Adresse aus den Einstellungen."""
    art = FEEDBACK_ARTEN.get(data.get("art"))
    if not art:
        raise ApiError("Bitte „Fehler melden“ oder „Verbesserungsvorschlag“ wählen")
    titel = text(data.get("titel"), "Titel", required=True)[:120]
    beschreibung = text(data.get("text"), "Beschreibung", required=True)[:5000]
    an = empfaenger_liste({"bericht_empfaenger": lade_einstellungen(con).get("feedback_empfaenger", "")})
    if not an:
        raise ApiError("Für Meldungen ist keine Empfängeradresse eingetragen. Bitte einem Admin Bescheid geben.", 503)
    if not auth.mail_eingerichtet():
        raise ApiError("E-Mail-Versand ist auf dem Server nicht eingerichtet", 503)
    if feedback_bremse.gesperrt(str(ich["id"])):
        raise ApiError("Zu viele Meldungen in kurzer Zeit. Bitte später erneut versuchen.", 429)
    name = con.execute("SELECT name FROM fachkraefte WHERE id=?", (ich["fachkraft_id"],)).fetchone() if ich["fachkraft_id"] else None
    zeilen = [
        f"{art} aus der KSS-App",
        "",
        f"Titel: {titel}",
        f"Von: {name[0] if name else ich['username']} ({ich['username']}, {rolle(ich)})"
        + (f", {ich['email']}" if ich["email"] else ""),
        f"Zeit: {datetime.now().strftime('%d.%m.%Y %H:%M')}",
        "",
        beschreibung,
    ]
    technik = data.get("technik")
    if isinstance(technik, dict):
        zeilen += ["", "--- Technische Angaben ---", f"App-Version: {VERSION}", f"Browser: {browser[:300]}"]
        zeilen += [f"{k}: {str(v)[:300]}" for k, v in list(technik.items())[:10]]
    feedback_bremse.fehler(str(ich["id"]))
    try:
        auth.sende_mail(an, f"[KSS-App] {art}: {titel}", "\n".join(zeilen), antwort_an=ich["email"] or None)
    except Exception as e:  # noqa: BLE001
        print(f"FEHLER beim Versand einer Meldung: {e!r}", flush=True)
        raise ApiError("Die Meldung konnte nicht verschickt werden. Bitte später erneut versuchen.", 502)
    print(f"Meldung „{art}: {titel}“ von {ich['username']} an {', '.join(an)} versendet", flush=True)
# Vergleichs-Hash, damit unbekannte Benutzernamen gleich lange dauern wie falsche Passwörter
DUMMY_HASH = auth.hash_passwort(auth.neues_token())


def benutzer_info(b):
    return {
        "id": b["id"], "username": b["username"], "email": b["email"] or "", "admin": bool(b["admin"]),
        "meister": bool(b["meister"]), "rolle": rolle(b), "berichte": darf_alles_sehen(b),
        "muss_aendern": bool(b["muss_aendern"]),
        "zwei_faktor": bool(b["totp_aktiv"]), "zwei_faktor_pflicht": zwei_faktor_pflicht(b),
        "zwei_faktor_fehlt": zwei_faktor_pflicht(b) and not b["totp_aktiv"],
        "routine": darf_routine(b),
        "passwort_gesetzt": b["pw_hash"] is not None, "erstellt": b["erstellt"], "letzter_login": b["letzter_login"],
        "fachkraft_id": b["fachkraft_id"],
    }


def finde_benutzer(con, username):
    return con.execute("SELECT * FROM benutzer WHERE username = ?", (username.strip(),)).fetchone()


def pruefe_email(email, required=False):
    email = text(email, "E-Mail", required=required)
    if email and not EMAIL_RE.match(email):
        raise ApiError("Bitte eine gültige E-Mail-Adresse angeben")
    return email


def sitzung_anlegen(con, benutzer_id):
    con.execute("DELETE FROM sitzungen WHERE ablauf < ?", (jetzt(),))
    token = auth.neues_token()
    ablauf = (datetime.now() + timedelta(days=auth.SITZUNG_TAGE)).isoformat(timespec="seconds")
    con.execute("INSERT INTO sitzungen VALUES (?,?,?,?)", (auth.token_hash(token), benutzer_id, ablauf, jetzt()))
    con.execute("UPDATE benutzer SET letzter_login=? WHERE id=?", (jetzt(), benutzer_id))
    return token


def cookie(token, max_age, https=False):
    c = f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
    return c + "; Secure" if COOKIE_SECURE or https else c


def setze_passwort(con, benutzer_id, pw, muss_aendern=False):
    con.execute("UPDATE benutzer SET pw_hash=?, muss_aendern=? WHERE id=?",
                (auth.hash_passwort(pw), int(muss_aendern), benutzer_id))
    con.execute("DELETE FROM sitzungen WHERE benutzer_id=?", (benutzer_id,))
    con.execute("DELETE FROM reset_tokens WHERE benutzer_id=?", (benutzer_id,))


def login(con, data):
    username = text(data.get("username"), "Benutzername", required=True)
    key = username.lower()
    if login_bremse.gesperrt(key):
        raise ApiError("Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen.", 429)
    b = finde_benutzer(con, username)
    if b and b["gesperrt"] and b["pw_hash"] is None:
        raise ApiError("Dein Zugang ist gesperrt. Bitte an einen Administrator wenden.", 403)
    if b and b["pw_hash"] is None:
        return None, {"erst_passwort": True, "username": b["username"]}
    if not auth.pruefe_passwort(data.get("passwort") or "", b["pw_hash"] if b else DUMMY_HASH) or not b:
        login_bremse.fehler(key)
        raise ApiError("Benutzername oder Passwort falsch", 401)
    if b["gesperrt"]:  # erst nach richtigem Passwort verraten
        raise ApiError("Dein Zugang ist gesperrt. Bitte an einen Administrator wenden.", 403)
    if b["totp_aktiv"]:
        # Passwort stimmt, jetzt noch der Code aus der Authenticator-App (Bremse erst danach zurücksetzen)
        con.execute("DELETE FROM anmelde_schritte WHERE ablauf < ?", (jetzt(),))
        token = auth.neues_token()
        ablauf = (datetime.now() + timedelta(minutes=auth.ZWISCHEN_MINUTEN)).isoformat(timespec="seconds")
        con.execute("INSERT INTO anmelde_schritte VALUES (?,?,?)", (auth.token_hash(token), b["id"], ablauf))
        return None, {"zweiter_faktor": True, "token": token}
    login_bremse.reset(key)
    return sitzung_anlegen(con, b["id"]), {"benutzer": benutzer_info(b)}


def zweiten_faktor_pruefen(con, b, code):
    """True, wenn der Code aus der App oder ein unbenutzter Notfall-Code stimmt (Notfall-Code wird verbraucht)."""
    schritt = auth.totp_pruefen(b["totp_secret"], code, b["totp_schritt"])
    if schritt:
        con.execute("UPDATE benutzer SET totp_schritt=? WHERE id=?", (schritt, b["id"]))
        return True
    cur = con.execute("DELETE FROM notfallcodes WHERE benutzer_id=? AND code_hash=?", (b["id"], auth.notfall_hash(code)))
    return cur.rowcount == 1


def login_code(con, data):
    token = text(data.get("token"), "Anmeldung", required=True)
    s = con.execute("SELECT benutzer_id FROM anmelde_schritte WHERE token_hash=? AND ablauf > ?",
                    (auth.token_hash(token), jetzt())).fetchone()
    if not s:
        raise ApiError("Die Anmeldung ist abgelaufen. Bitte neu mit Passwort anmelden.", 401)
    b = con.execute("SELECT * FROM benutzer WHERE id=?", (s["benutzer_id"],)).fetchone()
    if not b or b["gesperrt"]:
        raise ApiError("Dein Zugang ist gesperrt. Bitte an einen Administrator wenden.", 403)
    key = b["username"].lower()
    if login_bremse.gesperrt(key):
        raise ApiError("Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen.", 429)
    if not zweiten_faktor_pruefen(con, b, data.get("code")):
        login_bremse.fehler(key)
        con.commit()  # Fehlversuch nicht durch das Zurückrollen verlieren
        raise ApiError("Der Code stimmt nicht", 401)
    login_bremse.reset(key)
    con.execute("DELETE FROM anmelde_schritte WHERE token_hash=?", (auth.token_hash(token),))
    return sitzung_anlegen(con, b["id"]), {"benutzer": benutzer_info(b)}


def zwei_faktor_start(con, ich):
    if ich["totp_aktiv"]:
        raise ApiError("Die Zwei-Faktor-Anmeldung ist schon eingerichtet")
    geheimnis = auth.totp_geheimnis()
    con.execute("UPDATE benutzer SET totp_secret=?, totp_schritt=0 WHERE id=?", (geheimnis, ich["id"]))
    uri = auth.totp_uri(geheimnis, ich["username"])
    return {"qr": qr_svg(uri).decode(), "geheimnis": " ".join(geheimnis[i:i + 4] for i in range(0, len(geheimnis), 4))}


def zwei_faktor_bestaetigen(con, ich, data):
    b = con.execute("SELECT * FROM benutzer WHERE id=?", (ich["id"],)).fetchone()
    if b["totp_aktiv"] or not b["totp_secret"]:
        raise ApiError("Bitte die Einrichtung neu starten")
    schritt = auth.totp_pruefen(b["totp_secret"], data.get("code"))
    if not schritt:
        raise ApiError("Der Code stimmt nicht. Bitte den aktuellen Code aus der App eingeben.")
    con.execute("UPDATE benutzer SET totp_aktiv=1, totp_schritt=? WHERE id=?", (schritt, b["id"]))
    codes = auth.notfall_codes()
    con.execute("DELETE FROM notfallcodes WHERE benutzer_id=?", (b["id"],))
    con.executemany("INSERT INTO notfallcodes VALUES (?,?)", [(b["id"], auth.notfall_hash(c)) for c in codes])
    return codes


def zwei_faktor_entfernen(con, benutzer_id):
    con.execute("UPDATE benutzer SET totp_secret=NULL, totp_aktiv=0, totp_schritt=0 WHERE id=?", (benutzer_id,))
    con.execute("DELETE FROM notfallcodes WHERE benutzer_id=?", (benutzer_id,))


def erst_passwort(con, data):
    b = finde_benutzer(con, text(data.get("username"), "Benutzername", required=True))
    if not b or b["pw_hash"] is not None:
        raise ApiError("Für diesen Benutzer kann kein erstes Passwort festgelegt werden")
    if b["gesperrt"]:
        raise ApiError("Dein Zugang ist gesperrt. Bitte an einen Administrator wenden.", 403)
    pw = data.get("passwort") or ""
    fehler = auth.passwort_fehler(pw, data.get("passwort2") or "")
    if fehler:
        raise ApiError(fehler)
    email = pruefe_email(data.get("email"), required=not b["email"]) or b["email"]
    con.execute("UPDATE benutzer SET email=? WHERE id=?", (email, b["id"]))
    if b["fachkraft_id"]:
        con.execute("UPDATE fachkraefte SET email=? WHERE id=?", (email, b["fachkraft_id"]))
    setze_passwort(con, b["id"], pw)
    return sitzung_anlegen(con, b["id"])


def passwort_vergessen(con, data):
    kennung = text(data.get("kennung"), "Benutzername oder E-Mail", required=True)
    if not auth.mail_eingerichtet() or not PUBLIC_URL:
        raise ApiError("E-Mail-Versand ist nicht eingerichtet. Bitte an einen Administrator wenden.", 503)
    if reset_bremse.gesperrt(kennung.lower()):
        raise ApiError("Zu viele Anfragen. Bitte später erneut versuchen.", 429)
    reset_bremse.fehler(kennung.lower())
    b = con.execute(
        "SELECT * FROM benutzer WHERE (username = ? OR lower(email) = lower(?)) AND email != '' AND pw_hash IS NOT NULL"
        " AND gesperrt = 0",
        (kennung, kennung),
    ).fetchone()
    if b:
        token = auth.neues_token()
        ablauf = (datetime.now() + timedelta(minutes=auth.RESET_MINUTEN)).isoformat(timespec="seconds")
        con.execute("DELETE FROM reset_tokens WHERE benutzer_id=? OR ablauf < ?", (b["id"], jetzt()))
        con.execute("INSERT INTO reset_tokens VALUES (?,?,?)", (auth.token_hash(token), b["id"], ablauf))
        link = f"{PUBLIC_URL}/#reset={token}"
        try:
            auth.sende_mail(
                b["email"], "KSS-App: Passwort zurücksetzen",
                f"Hallo {b['username']},\n\nfür dein Konto in der KSS-App wurde ein neues Passwort angefordert.\n"
                f"Über diesen Link kannst du es innerhalb von {auth.RESET_MINUTEN} Minuten festlegen:\n\n{link}\n\n"
                "Wenn du das nicht angefordert hast, kannst du diese Mail ignorieren. Dein Passwort bleibt dann unverändert.\n",
            )
            print(f"Reset-Mail an Benutzer '{b['username']}' versendet", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"FEHLER beim Mailversand an '{b['username']}': {e!r}", flush=True)
    # Immer dieselbe Antwort, damit sich nicht prüfen lässt, welche Konten existieren
    return {"ok": True}


def passwort_reset(con, data):
    token = text(data.get("token"), "Link", required=True)
    r = con.execute(
        "SELECT benutzer_id FROM reset_tokens WHERE token_hash=? AND ablauf > ?", (auth.token_hash(token), jetzt())
    ).fetchone()
    if not r:
        raise ApiError("Der Link ist ungültig oder abgelaufen. Bitte neu anfordern.")
    if con.execute("SELECT gesperrt FROM benutzer WHERE id=?", (r["benutzer_id"],)).fetchone()[0]:
        raise ApiError("Dein Zugang ist gesperrt. Bitte an einen Administrator wenden.", 403)
    pw = data.get("passwort") or ""
    fehler = auth.passwort_fehler(pw, data.get("passwort2") or "")
    if fehler:
        raise ApiError(fehler)
    setze_passwort(con, r["benutzer_id"], pw)
    if con.execute("SELECT totp_aktiv FROM benutzer WHERE id=?", (r["benutzer_id"],)).fetchone()[0]:
        return None  # danach normal mit Passwort und Code anmelden – der Mail-Link allein reicht nicht
    return sitzung_anlegen(con, r["benutzer_id"])


def passwort_aendern(con, benutzer, data):
    b = con.execute("SELECT * FROM benutzer WHERE id=?", (benutzer["id"],)).fetchone()
    if not auth.pruefe_passwort(data.get("alt") or "", b["pw_hash"]):
        raise ApiError("Das bisherige Passwort ist falsch")
    pw = data.get("passwort") or ""
    fehler = auth.passwort_fehler(pw, data.get("passwort2") or "")
    if fehler:
        raise ApiError(fehler)
    setze_passwort(con, b["id"], pw)
    return sitzung_anlegen(con, b["id"])


def list_benutzer(con):
    return [benutzer_info(b) for b in con.execute("SELECT * FROM benutzer ORDER BY username")]


def anzahl_admins(con, ohne_id=None):
    return con.execute("SELECT COUNT(*) FROM benutzer WHERE admin=1 AND gesperrt=0 AND id != ?",
                       (ohne_id or 0,)).fetchone()[0]


def benutzer_sperren(con, id_, ich, gesperrt):
    b = con.execute("SELECT * FROM benutzer WHERE id=?", (id_,)).fetchone()
    if not b:
        raise ApiError("Benutzer nicht gefunden", 404)
    if gesperrt:
        if id_ == ich["id"]:
            raise ApiError("Du kannst deinen eigenen Zugang nicht sperren")
        if b["admin"] and anzahl_admins(con, id_) == 0:
            raise ApiError("Es muss mindestens ein nicht gesperrter Administrator bleiben")
        # Sofort raus: alle Sitzungen, angefangene Anmeldungen, Reset-Links und freigeschaltete Maschinen
        for tabelle in ("sitzungen", "anmelde_schritte", "reset_tokens", "freigaben"):
            con.execute(f"DELETE FROM {tabelle} WHERE benutzer_id=?", (id_,))
    con.execute("UPDATE benutzer SET gesperrt=? WHERE id=?", (int(bool(gesperrt)), id_))
    print(f"Zugang '{b['username']}' {'gesperrt' if gesperrt else 'entsperrt'} von {ich['username']}", flush=True)


def save_benutzer(con, data, id_=None, ich=None):
    username = text(data.get("username"), "Benutzername", required=True)
    if not USERNAME_RE.match(username):
        raise ApiError("Benutzername: 2–40 Zeichen, nur Buchstaben, Ziffern, Punkt, Minus, Unterstrich")
    email = pruefe_email(data.get("email"))
    r = data.get("rolle")
    if r is None:  # ältere Aufrufe mit admin-Haken
        r = "admin" if data.get("admin") in (True, 1, "1", "on", "true") else "benutzer"
    if r not in ("benutzer", "meister", "admin"):
        raise ApiError(f"Rolle '{r}' unbekannt")
    admin, meister = int(r == "admin"), int(r == "meister")
    routine = 1 if data.get("routine") in (True, 1, "1", "on", "true") else 0
    fachkraft_id = opt_id(data.get("fachkraft_id"))
    if fachkraft_id and not con.execute("SELECT 1 FROM fachkraefte WHERE id=?", (fachkraft_id,)).fetchone():
        raise ApiError("Fachkraft nicht gefunden")
    if fachkraft_id and con.execute("SELECT 1 FROM benutzer WHERE fachkraft_id=? AND id != ?",
                                    (fachkraft_id, id_ or 0)).fetchone():
        raise ApiError("Diese Fachkraft hat schon eine Anmeldung")
    if id_ and not admin and anzahl_admins(con, id_) == 0:
        raise ApiError("Es muss mindestens ein Administrator bleiben")
    try:
        if id_:
            con.execute("UPDATE benutzer SET username=?, email=?, admin=?, meister=?, fachkraft_id=?, routine=? WHERE id=?",
                        (username, email, admin, meister, fachkraft_id, routine, id_))
        else:
            id_ = con.execute(
                "INSERT INTO benutzer (username, email, admin, meister, fachkraft_id, routine, erstellt) "
                "VALUES (?,?,?,?,?,?,?)",
                (username, email, admin, meister, fachkraft_id, routine, jetzt()),
            ).lastrowid
    except sqlite3.IntegrityError:
        raise ApiError(f"Benutzername '{username}' ist bereits vergeben")
    return id_


# ---------- HTTP ----------

# Ohne Anmeldung erreichbar
OEFFENTLICH = {("GET", "health"), ("GET", "me"), ("POST", "login"), ("POST", "logout"),
               ("POST", "erst-passwort"), ("POST", "passwort-vergessen"), ("POST", "passwort-reset"),
               ("POST", "login-code")}

RESSOURCEN = {
    "fachkraefte": ("fachkraefte", list_fachkraefte, save_fachkraft),
    "kss": ("kss", list_kss, save_kss),
    "zusaetze": ("zusaetze", list_zusaetze, save_zusatz),
    "maschinen": ("maschinen", list_maschinen, save_maschine),
    "messmittel": ("messmittel", list_messmittel, save_messmittel),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "KSSApp/1.0"

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    def send(self, status, body, ctype="application/json; charset=utf-8", extra=None):
        if not isinstance(body, (bytes, str)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        if self.headers.get("Content-Type", "").startswith("application/json"):
            return json.loads(raw or b"{}")
        return raw.decode("utf-8-sig", errors="replace")

    def route(self, method):
        url = urlparse(self.path)
        teile = [p for p in url.path.split("/") if p]
        q = {k: v[0] for k, v in parse_qs(url.query).items()}

        if not teile or teile[0] != "api":
            return self.static(url.path) if method == "GET" else self.send(405, {"fehler": "Nicht erlaubt"})

        teile = teile[1:]
        res = teile[0] if teile else ""
        id_ = int(teile[1]) if len(teile) > 1 and teile[1].isdigit() else None
        aktion = teile[2] if len(teile) > 2 else ""

        # Schutz gegen Cross-Site-Requests: fremde Seiten können diesen Header nicht setzen
        if method != "GET" and self.headers.get("X-KSS") != "1":
            raise ApiError("Ungültige Anfrage", 403)

        # Hinter Pangolin kommt die Anfrage per HTTPS an, dann das Cookie nur über HTTPS senden
        https = self.headers.get("X-Forwarded-Proto", "").lower() == "https"

        with db() as con:
            self.inaktiv_abgemeldet = False
            ich, token = self.sitzung(con)
            if self.inaktiv_abgemeldet and (method, res) not in OEFFENTLICH or (res == "me" and self.inaktiv_abgemeldet):
                stunden = auth.INAKTIV_MINUTEN // 60
                raise ApiError(f"Du wurdest nach {stunden} Stunden ohne Aktivität abgemeldet. Bitte neu anmelden.", 401)
            if (method, res) not in OEFFENTLICH and not ich:
                raise ApiError("Bitte anmelden", 401)
            if ich and ich["muss_aendern"] and (method, res) not in OEFFENTLICH and res != "passwort-aendern":
                raise ApiError("Bitte zuerst ein neues Passwort vergeben", 403)
            if (ich and zwei_faktor_pflicht(ich) and not ich["totp_aktiv"] and (method, res) not in OEFFENTLICH
                    and res not in ("2fa", "passwort-aendern")):
                raise ApiError("Bitte zuerst die Zwei-Faktor-Anmeldung einrichten", 403, zwei_faktor_einrichten=True)

            def nur_admin():
                if not ich["admin"]:
                    raise ApiError("Nur für Administratoren", 403)

            def nur_berichte():
                if not darf_alles_sehen(ich):
                    raise ApiError("Nur für Administratoren und Meister", 403)

            if res == "health" and method == "GET":
                con.execute("SELECT 1")
                return self.send(200, {"ok": True, "version": VERSION})
            if res == "me" and method == "GET":
                if not ich:
                    raise ApiError("Bitte anmelden", 401)
                return self.send(200, {"benutzer": benutzer_info(ich), "mail": auth.mail_eingerichtet(), "version": VERSION})
            if res == "feedback" and method == "POST":
                feedback_senden(con, ich, self.body(), self.headers.get("User-Agent", ""))
                return self.send(200, {"ok": True})
            if res == "login-code" and method == "POST":
                neu, antwort = login_code(con, self.body())
                return self.send(200, antwort, extra={"Set-Cookie": cookie(neu, auth.SITZUNG_TAGE * 86400, https)})
            if res == "2fa":
                schritt = teile[1] if len(teile) > 1 else ""
                if method == "GET" and not schritt:
                    n = con.execute("SELECT COUNT(*) FROM notfallcodes WHERE benutzer_id=?", (ich["id"],)).fetchone()[0]
                    return self.send(200, {"aktiv": bool(ich["totp_aktiv"]), "pflicht": zwei_faktor_pflicht(ich),
                                           "notfallcodes_uebrig": n})
                if method == "POST" and schritt == "start":
                    return self.send(200, zwei_faktor_start(con, ich))
                if method == "POST" and schritt == "bestaetigen":
                    return self.send(200, {"notfallcodes": zwei_faktor_bestaetigen(con, ich, self.body())})
                if method == "POST" and schritt == "aus":
                    if zwei_faktor_pflicht(ich):
                        raise ApiError("Für Admins und Meister ist die Zwei-Faktor-Anmeldung Pflicht")
                    if not auth.pruefe_passwort(self.body().get("passwort") or "", ich["pw_hash"]):
                        raise ApiError("Das Passwort ist falsch")
                    zwei_faktor_entfernen(con, ich["id"])
                    return self.send(200, {"ok": True})
            if res == "login" and method == "POST":
                neu, antwort = login(con, self.body())
                return self.send(200, antwort, extra={"Set-Cookie": cookie(neu, auth.SITZUNG_TAGE * 86400, https)} if neu else None)
            if res == "logout" and method == "POST":
                if token:
                    con.execute("DELETE FROM sitzungen WHERE token_hash=?", (auth.token_hash(token),))
                if ich:
                    # Freigeschaltete Maschinen gelten bis zum Abmelden
                    con.execute("DELETE FROM freigaben WHERE benutzer_id=?", (ich["id"],))
                return self.send(200, {"ok": True}, extra={"Set-Cookie": cookie("", 0, https)})
            if res == "erst-passwort" and method == "POST":
                neu = erst_passwort(con, self.body())
                return self.send(200, {"ok": True}, extra={"Set-Cookie": cookie(neu, auth.SITZUNG_TAGE * 86400, https)})
            if res == "passwort-vergessen" and method == "POST":
                return self.send(200, passwort_vergessen(con, self.body()))
            if res == "passwort-reset" and method == "POST":
                neu = passwort_reset(con, self.body())
                if not neu:
                    return self.send(200, {"ok": True, "anmelden": True})
                return self.send(200, {"ok": True}, extra={"Set-Cookie": cookie(neu, auth.SITZUNG_TAGE * 86400, https)})
            if res == "passwort-aendern" and method == "POST":
                neu = passwort_aendern(con, ich, self.body())
                return self.send(200, {"ok": True}, extra={"Set-Cookie": cookie(neu, auth.SITZUNG_TAGE * 86400, https)})

            if res == "messmittel" and method == "POST" and id_ and aktion == "pruefung":
                nur_admin()
                messmittel_pruefung_erfassen(con, ich, id_, self.body())
                return self.send(201, {"ok": True})
            if res == "unterweisungen":
                nur_admin()
                if method == "GET":
                    return self.send(200, list_unterweisungen(con, opt_id(q.get("fachkraft_id"))))
                if method == "POST":
                    return self.send(201, {"anzahl": unterweisung_erfassen(con, ich, self.body())})
            if res == "berichtsfreigaben":
                if method == "GET" and not id_:
                    nur_berichte()
                    return self.send(200, freigabe_uebersicht(con))
                if method == "GET" and id_ and aktion in ("pdf", "xlsx"):
                    nur_berichte()
                    r = con.execute(f"SELECT jahr, zeit, {aktion} FROM berichtsfreigaben WHERE id=?", (id_,)).fetchone()
                    if not r:
                        raise ApiError("Freigabe nicht gefunden", 404)
                    name = f"KSS-Dokumentation_{r['jahr']}_freigegeben_{r['zeit'][:10]}.{aktion}"
                    return self.send(200, bytes(r[aktion]), "application/pdf" if aktion == "pdf" else XLSX_MIME,
                                     {"Content-Disposition": f'attachment; filename="{name}"'})
                if method == "POST" and not id_:
                    nur_admin()
                    return self.send(201, {"id": bericht_freigeben(con, ich, self.body())})
            if res == "rundgang":
                if method == "GET" and not id_:
                    rg = aktiver_rundgang(con)
                    return self.send(200, {"darf": darf_routine(ich), "aktiv": rundgang_info(con, rg) if rg and darf_routine(ich) else None,
                                           "letzte": list_rundgaenge(con) if darf_routine(ich) else []})
                if not darf_routine(ich):
                    raise ApiError("Den Routine-Rundgang dürfen nur dafür eingewiesene Personen durchführen", 403)
                if method == "POST" and not id_:
                    return self.send(201, {"id": rundgang_starten(con, ich)})
                if method == "POST" and id_ and aktion == "auslassen":
                    rundgang_auslassen(con, ich, id_, self.body())
                    return self.send(200, {"ok": True})
                if method == "POST" and id_ and aktion == "zuruecknehmen":
                    rundgang_zuruecknehmen(con, ich, id_, self.body())
                    return self.send(200, {"ok": True})
                if method == "POST" and id_ and aktion == "abschliessen":
                    rundgang_beenden(con, ich, id_)
                    self.nachher.append(lambda: threading.Thread(target=rundgang_mails, args=(id_,), daemon=True).start())
                    return self.send(200, {"ok": True})
                if method == "POST" and id_ and aktion == "abbrechen":
                    nur_admin()
                    rundgang_beenden(con, ich, id_, abbrechen=True)
                    return self.send(200, {"ok": True})
            if res == "protokoll" and method == "GET":
                nur_admin()
                return self.send(200, list_protokoll(con, q))
            if res == "pruefstatus" and method == "GET":
                nur_berichte()
                return self.send(200, pruefstatus(con))
            if res == "erinnerung-senden" and method == "POST":
                nur_admin()
                fehler = erinnerung_senden(immer=True)
                if fehler:
                    raise ApiError(fehler, 502)
                return self.send(200, {"an": empfaenger_liste(lade_einstellungen(con))})
            if res == "personen":
                nur_admin()
                if method == "GET":
                    return self.send(200, list_personen(con))
                if method == "POST" and not id_:
                    daten = self.body()
                    neu_id = save_person(con, daten, None, ich)
                    protokolliere(con, ich["username"], "angelegt", "personen", neu_id, stamm_text(daten))
                    return self.send(201, {"id": neu_id})
                if method == "PUT" and id_:
                    daten = self.body()
                    save_person(con, daten, id_, ich)
                    protokolliere(con, ich["username"], "geändert", "personen", id_, stamm_text(daten))
                    return self.send(200, {"id": id_})
                if method == "DELETE" and id_:
                    b = con.execute("SELECT * FROM benutzer WHERE fachkraft_id=?", (id_,)).fetchone()
                    if b:
                        anmeldung_entfernen(con, b, ich)
                    con.execute("DELETE FROM fachkraefte WHERE id=?", (id_,))
                    return self.send(200, {"ok": True})
            if res == "benutzer":
                nur_admin()
                if method == "GET":
                    return self.send(200, list_benutzer(con))
                if method == "POST" and not id_:
                    return self.send(201, {"id": save_benutzer(con, self.body())})
                if method == "PUT" and id_:
                    save_benutzer(con, self.body(), id_)
                    return self.send(200, {"id": id_})
                if method == "POST" and id_ and aktion == "sperren":
                    gesperrt = bool(self.body().get("gesperrt"))
                    benutzer_sperren(con, id_, ich, gesperrt)
                    protokolliere(con, ich["username"], "Zugang gesperrt" if gesperrt else "Zugang entsperrt", "benutzer", id_)
                    return self.send(200, {"ok": True})
                if method == "POST" and id_ and aktion == "2fa-zuruecksetzen":
                    # z. B. Handy verloren: Person richtet die App bei der nächsten Anmeldung neu ein
                    if id_ == ich["id"]:
                        raise ApiError("Die eigene Zwei-Faktor-Anmeldung kann nur ein anderer Admin zurücksetzen")
                    zwei_faktor_entfernen(con, id_)
                    con.execute("DELETE FROM sitzungen WHERE benutzer_id=?", (id_,))
                    protokolliere(con, ich["username"], "Zwei-Faktor zurückgesetzt", "benutzer", id_)
                    return self.send(200, {"ok": True})
                if method == "POST" and id_ and aktion == "passwort-zuruecksetzen":
                    if id_ == ich["id"]:
                        raise ApiError("Eigenes Passwort bitte über „Passwort ändern“ ändern")
                    # Einmal-Passwort statt leerem Passwort: sonst könnte bis zur nächsten Anmeldung jeder,
                    # der den Benutzernamen kennt, ein Passwort festlegen. Alle Sitzungen enden.
                    if not con.execute("SELECT 1 FROM benutzer WHERE id=?", (id_,)).fetchone():
                        raise ApiError("Benutzer nicht gefunden", 404)
                    einmal = auth.einmal_passwort()
                    setze_passwort(con, id_, einmal, muss_aendern=True)
                    protokolliere(con, ich["username"], "Passwort zurückgesetzt", "benutzer", id_)
                    return self.send(200, {"einmal_passwort": einmal})
                if method == "DELETE" and id_:
                    if id_ == ich["id"]:
                        raise ApiError("Du kannst dich nicht selbst löschen")
                    if anzahl_admins(con, id_) == 0:
                        raise ApiError("Es muss mindestens ein Administrator bleiben")
                    con.execute("DELETE FROM benutzer WHERE id=?", (id_,))
                    return self.send(200, {"ok": True})

            if res == "qr.svg" and method == "GET":
                return self.send(200, qr_svg(q.get("text", "")), "image/svg+xml")
            if res == "config" and method == "GET":
                return self.send(200, {"public_url": PUBLIC_URL, "inaktiv_minuten": auth.INAKTIV_MINUTEN, "gruende": GRUENDE_AUSWAHL, "routine_grund": ROUTINE_GRUND, "zusatz_einheiten": ZUSATZ_EINHEITEN, "bemerkungen": bemerkungen_liste(con), "konz_ampel": KONZ_AMPEL, "nitrit_grenze": NITRIT_GRENZE,
                                       "ph_min": PH_MIN, "ph_max": PH_MAX, "massnahmen": MASSNAHMEN,
                                       "pruef_intervall": int(lade_einstellungen(con).get("pruef_intervall") or 7),
                                       "wochentage": WOCHENTAGE, "sicht_merkmale": SICHT_MERKMALE,
                                       "gruende_wasser": GRUENDE_WASSER, "nitrat_grenze": NITRAT_GRENZE,
                                       "messmittel_arten": MESSMITTEL_ARTEN, "mm_pruefarten": MM_PRUEFARTEN,
                                       "mm_ergebnisse": MM_ERGEBNISSE, "unterweisung_thema": UNTERWEISUNG_THEMA})
            if res == "maschinen" and method == "GET" and id_ and aktion == "kontakt":
                # Zuständige Fachkraft einer Maschine für den Versand-Dialog
                ids = sichtbare_maschinen(con, ich)
                if ids is not None and id_ not in ids:
                    raise ApiError("Diese Maschine ist für dich nicht freigeschaltet", 403)
                f = con.execute("""SELECT f.id, f.name, f.handy, f.email FROM maschinen m
                                   JOIN fachkraefte f ON f.id = m.fachkraft_id WHERE m.id=? AND f.versteckt = 0""", (id_,)).fetchone()
                return self.send(200, {"zustaendig": dict(f) if f else None})
            if res in RESSOURCEN:
                tabelle, lister, saver = RESSOURCEN[res]
                if method == "GET":
                    liste = lister(con)
                    if res == "fachkraefte" and not ich["admin"]:
                        # Versteckte Personen nur für Admins (Zuordnung der Maschinen); der eigene Eintrag bleibt
                        liste = [f for f in liste if not f["versteckt"] or f["id"] == ich["fachkraft_id"]]
                    return self.send(200, liste if darf_alles_sehen(ich) else ohne_kontakte(res, liste))
                nur_admin()
                if method == "POST":
                    daten = self.body()
                    neu_id = saver(con, daten)
                    protokolliere(con, ich["username"], "angelegt", res, neu_id, stamm_text(daten))
                    return self.send(201, {"id": neu_id})
                if method == "PUT" and id_:
                    daten = self.body()
                    saver(con, daten, id_)
                    protokolliere(con, ich["username"], "geändert", res, id_, stamm_text(daten))
                    return self.send(200, {"id": id_})
                if method == "DELETE" and id_:
                    if res == "messmittel":
                        anzahl = con.execute("SELECT COUNT(*) FROM messungen WHERE messmittel_ids LIKE ?",
                                             (f"%,{id_},%",)).fetchone()[0]
                        if anzahl:
                            raise ApiError(f"Das Messmittel wurde bei {anzahl} Messungen verwendet und kann deshalb nicht "
                                           "gelöscht werden. Bitte stattdessen „Außer Betrieb“ setzen (Bearbeiten).")
                    if res == "maschinen":
                        anzahl = con.execute("SELECT COUNT(*) FROM messungen WHERE maschine_id=?", (id_,)).fetchone()[0]
                        if anzahl:
                            # Nachweispflicht: Messungen dürfen nicht mit der Maschine verschwinden
                            raise ApiError(f"Die Maschine hat {anzahl} Messungen und kann deshalb nicht gelöscht werden. "
                                           "Bitte stattdessen „Außer Betrieb“ setzen (Bearbeiten).")
                    alt = con.execute(f"SELECT * FROM {tabelle} WHERE id=?", (id_,)).fetchone()
                    con.execute(f"DELETE FROM {tabelle} WHERE id=?", (id_,))
                    if alt:
                        protokolliere(con, ich["username"], "gelöscht", res, id_,
                                      alt["arbeitsplatz"] if res == "maschinen"
                                      else alt["bezeichnung"] if res == "messmittel" else alt["name"])
                    if res == "kss":
                        con.execute("DELETE FROM logos WHERE id=?", (f"kss:{id_}",))
                        con.execute("DELETE FROM datenblaetter WHERE kss_id=?", (id_,))
                    return self.send(200, {"ok": True})
            if res == "messungen" and method == "POST" and id_ and aktion == "bericht-senden":
                # Aus dem Versand-Dialog: Jahresbericht der Maschine als PDF an ausgewählte Fachkräfte.
                # Nur Adressen aus den Stammdaten, damit die App nicht an beliebige Adressen mailt.
                m = con.execute("SELECT maschine_id, datum FROM messungen WHERE id=?", (id_,)).fetchone()
                if not m:
                    raise ApiError("Messung nicht gefunden", 404)
                if not auth.mail_eingerichtet():
                    raise ApiError("E-Mail-Versand ist auf dem Server nicht eingerichtet", 503)
                if darf_alles_sehen(ich):
                    bekannt = {r["email"].strip().lower(): r["email"].strip()
                               for r in con.execute("SELECT email FROM fachkraefte WHERE email != '' AND versteckt = 0")}
                    for a in empfaenger_liste(lade_einstellungen(con)):
                        bekannt.setdefault(a.lower(), a)
                else:
                    # Normale Benutzer: nur an die zuständige Fachkraft einer freigeschalteten Maschine
                    ids = sichtbare_maschinen(con, ich)
                    if m["maschine_id"] not in ids:
                        raise ApiError("Diese Maschine ist für dich nicht freigeschaltet", 403)
                    z = con.execute("""SELECT f.email FROM maschinen ma JOIN fachkraefte f ON f.id = ma.fachkraft_id
                                       WHERE ma.id=? AND f.email != '' AND f.versteckt = 0""", (m["maschine_id"],)).fetchone()
                    bekannt = {z["email"].strip().lower(): z["email"].strip()} if z else {}
                an = []
                for a in (self.body().get("an") or []):
                    adresse = bekannt.get(str(a).strip().lower())
                    if not adresse:
                        raise ApiError(f"An '{a}' darfst du nicht senden" if not darf_alles_sehen(ich)
                                       else f"'{a}' ist keine hinterlegte Adresse einer Fachkraft")
                    if adresse not in an:
                        an.append(adresse)
                if not an:
                    raise ApiError("Bitte mindestens eine Fachkraft mit E-Mail auswählen")
                fehler = bericht_senden(f"Versand durch {ich['username']}", m["maschine_id"], an,
                                        int(m["datum"][:4]), mit_excel=False)
                if fehler:
                    raise ApiError(fehler, 502)
                return self.send(200, {"an": an})
            if res == "sichtbar" and method == "GET":
                ids = sichtbare_maschinen(con, ich)
                return self.send(200, {"maschinen": None if ids is None else sorted(ids)})
            if res == "freischalten" and method == "POST":
                # Vom QR-Etikett: Maschine bis zum Abmelden in „Messungen“ sichtbar machen
                mid = opt_id(self.body().get("maschine_id"))
                if not mid or not con.execute("SELECT 1 FROM maschinen WHERE id=?", (mid,)).fetchone():
                    raise ApiError("Maschine nicht gefunden", 404)
                freischalten(con, ich, mid)
                return self.send(200, {"ok": True})
            if res == "messungen":
                if method == "GET":
                    if not darf_alles_sehen(ich):
                        q.pop("mit_storniert", None)
                    liste = list_messungen(con, {**q, "nur_ids": sichtbare_maschinen(con, ich)})
                    return self.send(200, liste if darf_alles_sehen(ich) else ohne_kontakte("messungen", liste))
                if method == "POST" and id_ and aktion == "massnahme":
                    massnahme_erfassen(con, ich, id_, self.body())
                    return self.send(201, {"ok": True})
                if method == "POST" and id_ and aktion == "stornieren":
                    nur_admin()
                    messung_stornieren(con, ich, id_, self.body())
                    return self.send(200, {"ok": True})
                if method == "POST":
                    daten = self.body()
                    rid = opt_id(daten.get("rundgang_id"))
                    if rid:
                        # Routinemessung im Rundgang: nur mit Berechtigung, nur offene Maschinen, Grund fest
                        if not darf_routine(ich):
                            raise ApiError("Den Routine-Rundgang dürfen nur dafür eingewiesene Personen durchführen", 403)
                        rundgang_pruefen(con, rid)
                        if rundgang_maschine(con, rid, opt_id(daten.get("maschine_id")))["status"] != "offen":
                            raise ApiError("Diese Maschine ist in diesem Rundgang schon erledigt")
                        daten["grund"] = ROUTINE_GRUND
                    elif daten.get("grund") == ROUTINE_GRUND:
                        raise ApiError("Die wöchentliche Routinemessung bitte über den Routine-Rundgang erfassen")
                    m = save_messung(con, daten, erfasst_von=ich["username"], massnahme_pflicht=True)
                    if rid:
                        con.execute("UPDATE messungen SET rundgang_id=? WHERE id=?", (rid, m["id"]))
                        con.execute("""UPDATE rundgang_maschinen SET status='gemessen', messung_id=?, zeit=?, von=?
                                       WHERE rundgang_id=? AND maschine_id=?""",
                                    (m["id"], jetzt(), ich["username"], rid, m["maschine_id"]))
                        m["rundgang_id"] = rid
                    protokolliere(con, ich["username"], "Messung angelegt", "messung", m["id"], messung_kurz(m, con))
                    wirksamkeit_pruefen(con, m)
                    freischalten(con, ich, m["maschine_id"])
                    # Im Rundgang kommen die Berichte gesammelt nach dem Abschluss
                    empfaenger = messung_empfaenger(con, m) if auth.mail_eingerichtet() and not rid else []
                    if empfaenger:
                        anlass = f"Messung vom {datum_de(m['datum'])} ({m.get('fachkraft') or ich['username']})"
                        # Jahr der Messung, auch wenn sie nachträglich erfasst wird
                        self.nachher.append(lambda: bericht_im_hintergrund(anlass, m["maschine_id"], empfaenger,
                                                                           int(m["datum"][:4])))
                    return self.send(201, {"messung": m, "warnungen": bewertung(m), "bericht_an": empfaenger})
                if method == "DELETE" and id_:
                    raise ApiError("Messungen werden nicht gelöscht, sondern mit Grund storniert", 405)
            if res == "export.csv" and method == "GET":
                name = f"KSS-Messungen_{date.today().isoformat()}.csv"
                return self.send(200, to_csv(list_messungen(con, {**q, "nur_ids": sichtbare_maschinen(con, ich)})),
                                 "text/csv; charset=utf-8",
                                 {"Content-Disposition": f'attachment; filename="{name}"'})
            if res == "bericht-jahre" and method == "GET":
                nur_berichte()
                jahre = [int(r[0]) for r in con.execute(
                    "SELECT DISTINCT substr(datum, 1, 4) FROM messungen ORDER BY 1 DESC")]
                return self.send(200, jahre or [date.today().year])
            if res in ("bericht.xlsx", "bericht.pdf") and method == "GET":
                # Jahr (?jahr=) oder – nur für Admins – ein freier Zeitraum (?von=&bis=)
                jahr = int(q.get("jahr") or date.today().year)
                von_bis, beschriftung, datei_teil = None, None, jahr
                if q.get("von") or q.get("bis"):
                    nur_berichte()
                    von_bis, (beschriftung, datei_teil) = zeitraum_von_bis(q.get("von"), q.get("bis"))
                mid = opt_id(q.get("maschine_id"))
                daten = bericht_xlsx(con, jahr, mid, sichtbare_maschinen(con, ich), von_bis, beschriftung)
                maschine = con.execute(MASCHINEN_SQL + " WHERE m.id=?", (mid,)).fetchone() if mid else None
                if res == "bericht.pdf":
                    daten = bericht_pdf(daten)
                    if not daten:
                        raise ApiError("PDF konnte nicht erzeugt werden", 503)
                    ctype, endung = "application/pdf", "pdf"
                else:
                    ctype, endung = XLSX_MIME, "xlsx"
                name = bericht_dateiname(datei_teil, maschine, endung)
                return self.send(200, daten, ctype, {"Content-Disposition": f'attachment; filename="{name}"'})
            if res == "bericht-senden" and method == "POST":
                nur_admin()
                fehler = bericht_senden(f"Testversand von {ich['username']}")
                if fehler:
                    raise ApiError(fehler, 502)
                return self.send(200, {"an": empfaenger_liste(lade_einstellungen(con))})
            if res == "mail-test" and method == "POST":
                nur_admin()
                return self.send(200, mail_test(con, self.body()))
            if res == "backup" and method == "POST":
                nur_admin()
                if len(teile) > 1 and teile[1] == "ziel-einrichten":
                    try:
                        sicherung.ziel_einrichten(lade_einstellungen(con)["backup_ziel"])
                    except OSError as err:
                        raise ApiError(f"Kennungsdatei konnte nicht angelegt werden: {err.strerror or err}", 502)
                    except RuntimeError as err:
                        raise ApiError(str(err), 400)
                    return self.send(200, {"status": backup_status(lade_einstellungen(con))})
                try:
                    erg = backup_ausfuehren(f"von Hand ({ich['username']})")
                except Exception as err:  # noqa: BLE001
                    raise ApiError(f"Backup fehlgeschlagen: {err}", 502)
                return self.send(200, {"backup": erg, "status": backup_status(lade_einstellungen(con))})
            if res == "bemerkungen" and method == "PUT":
                nur_admin()
                return self.send(200, {"bemerkungen": save_bemerkungen(con, self.body())})
            if res == "einstellungen":
                nur_admin()
                if method == "GET":
                    e = lade_einstellungen(con)
                    e["firmenlogo"] = bool(con.execute("SELECT 1 FROM logos WHERE id='firma'").fetchone())
                    e["mail_eingerichtet"] = auth.mail_eingerichtet()
                    e["mail_quelle"] = "app" if e.get("smtp_host") else ("env" if auth.env_mail_config()["host"] else None)
                    e["smtp_passwort_gesetzt"] = bool(e.pop("smtp_passwort", ""))
                    e["backup_status"] = backup_status(e)
                    for k in ("backup_letztes", "backup_fehler", "backup_tag"):
                        e.pop(k, None)
                    return self.send(200, e)
                if method == "PUT":
                    vorher = lade_einstellungen(con)
                    save_einstellungen(con, self.body())
                    nachher = lade_einstellungen(con)
                    geaendert = [k for k in nachher if k not in ("smtp_passwort",) and k in EINSTELLUNGEN_STANDARD
                                 or k.startswith("smtp_")]
                    geaendert = sorted({k for k in geaendert if vorher.get(k) != nachher.get(k)})
                    if geaendert:
                        protokolliere(con, ich["username"], "Einstellungen geändert", "einstellungen", None,
                                      ", ".join(geaendert))
                    return self.send(200, {"ok": True})
            if res == "logo" and len(teile) >= 2:
                lid = logo_id(teile[1], teile[2] if len(teile) > 2 and teile[2].isdigit() else None)
                if method == "GET":
                    r = con.execute("SELECT mime, daten FROM logos WHERE id=?", (lid,)).fetchone()
                    if not r:
                        raise ApiError("Kein Logo", 404)
                    return self.send(200, bytes(r["daten"]), r["mime"])
                nur_admin()
                if method == "PUT":
                    save_logo(con, lid, self.body())
                    return self.send(200, {"ok": True})
                if method == "DELETE":
                    con.execute("DELETE FROM logos WHERE id=?", (lid,))
                    return self.send(200, {"ok": True})
            if res == "datenblaetter":
                if method == "GET" and id_:
                    r = con.execute("SELECT dateiname, daten FROM datenblaetter WHERE id=?", (id_,)).fetchone()
                    if not r:
                        raise ApiError("Datenblatt nicht gefunden", 404)
                    name = r["dateiname"]
                    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace('"', "_")
                    return self.send(200, bytes(r["daten"]), "application/pdf", {
                        "Content-Disposition": f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
                        "X-Content-Type-Options": "nosniff"})
                nur_admin()
                if method == "POST" and not id_:
                    if self.headers.get("Content-Type", "") != "application/pdf":
                        raise ApiError("Bitte eine PDF-Datei verwenden")
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > DATENBLATT_MAX:
                        raise ApiError("PDF ist zu groß (maximal 20 MB)", 413)
                    roh = self.rfile.read(n) if n else b""
                    neu = save_datenblatt(con, int(q.get("kss_id") or 0), q.get("name"), roh, ich["username"])
                    return self.send(201, {"id": neu})
                if method == "DELETE" and id_:
                    con.execute("DELETE FROM datenblaetter WHERE id=?", (id_,))
                    return self.send(200, {"ok": True})
            if res == "import" and method == "POST":
                nur_admin()
                erg = import_csv(con, self.body(), q.get("probelauf") == "1", f"Import ({ich['username']})")
                if not erg["probelauf"] and erg["importiert"]:
                    protokolliere(con, ich["username"], "CSV-Import", "messung", None,
                                  f"{erg['importiert']} Messungen importiert, {len(erg['fehler'])} Fehler")
                return self.send(200, erg)
            if res == "backup.json" and method == "GET":
                nur_admin()
                name = f"KSS-Backup_{date.today().isoformat()}.json"
                return self.send(200, backup(con), extra={"Content-Disposition": f'attachment; filename="{name}"'})
        return self.send(404, {"fehler": "Unbekannte Adresse"})

    def sitzung(self, con):
        """(Benutzer, Token) aus dem Sitzungs-Cookie, oder (None, None)."""
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except Exception:  # noqa: BLE001
            return None, None
        if COOKIE_NAME not in jar or not jar[COOKIE_NAME].value:
            return None, None
        token = jar[COOKIE_NAME].value
        th = auth.token_hash(token)
        s = con.execute("SELECT benutzer_id, zuletzt FROM sitzungen WHERE token_hash=? AND ablauf > ?",
                        (th, jetzt())).fetchone()
        if not s:
            return None, None
        jetzt_dt = datetime.now()
        zuletzt = datetime.fromisoformat(s["zuletzt"]) if s["zuletzt"] else jetzt_dt
        if jetzt_dt - zuletzt > timedelta(minutes=auth.INAKTIV_MINUTEN):
            # Zwangsabmeldung wegen Inaktivität. Freigeschaltete Maschinen verfallen wie beim Abmelden,
            # außer der Benutzer ist auf einem anderen Gerät noch angemeldet.
            con.execute("DELETE FROM sitzungen WHERE token_hash=?", (th,))
            if not con.execute("SELECT 1 FROM sitzungen WHERE benutzer_id=? AND ablauf > ?",
                               (s["benutzer_id"], jetzt())).fetchone():
                con.execute("DELETE FROM freigaben WHERE benutzer_id=?", (s["benutzer_id"],))
            con.commit()
            self.inaktiv_abgemeldet = True
            return None, None
        if not s["zuletzt"] or jetzt_dt - zuletzt > timedelta(minutes=1):  # nicht bei jeder Anfrage schreiben
            con.execute("UPDATE sitzungen SET zuletzt=? WHERE token_hash=?", (jetzt(), th))
        b = con.execute("SELECT * FROM benutzer WHERE id=?", (s["benutzer_id"],)).fetchone()
        if not b or b["gesperrt"]:
            return None, None
        return b, token

    def static(self, pfad):
        pfad = "index.html" if pfad in ("", "/") else pfad.lstrip("/")
        datei = (STATIC / pfad).resolve()
        if STATIC not in datei.parents or not datei.is_file():
            return self.send(404, "Nicht gefunden", "text/plain; charset=utf-8")
        if datei.suffix == ".webmanifest":
            ctype = "application/manifest+json"
        else:
            ctype = mimetypes.guess_type(datei.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith(("javascript", "json")):
            ctype += "; charset=utf-8"
        inhalt = datei.read_bytes()
        if datei.name in MIT_VERSION:
            inhalt = inhalt.replace(b"__VERSION__", VERSION.encode())
        self.send(200, inhalt, ctype)

    def handle_method(self, method):
        self.nachher = []  # Aufgaben, die erst nach dem Commit laufen dürfen
        try:
            self.route(method)
            for aufgabe in self.nachher:
                aufgabe()
        except ApiError as e:
            self.send(e.status, {"fehler": str(e), **e.extra})
        except (ValueError, json.JSONDecodeError) as e:
            self.send(400, {"fehler": f"Ungültige Eingabe: {e}"})
        except Exception as e:  # noqa: BLE001
            print("FEHLER:", repr(e))
            self.send(500, {"fehler": "Interner Fehler"})

    def do_GET(self):
        self.handle_method("GET")

    def do_POST(self):
        self.handle_method("POST")

    def do_PUT(self):
        self.handle_method("PUT")

    def do_DELETE(self):
        self.handle_method("DELETE")


def main():
    ap = argparse.ArgumentParser(description="KSS-App Server")
    ap.add_argument("--host", default="0.0.0.0", help="0.0.0.0 = im ganzen Netzwerk erreichbar")
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()
    init_db()
    backup_zeitplan_starten()
    erinnerung_zeitplan_starten()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)

    def beenden(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, beenden)  # docker stop sauber beenden
    print(f"KSS-App {VERSION} läuft auf http://localhost:{args.port}  (Datenbank: {DB_PATH})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nBeendet.")


if __name__ == "__main__":
    main()
