"""Tägliche Sicherung: SQLite-Datenbank + lesbare Exporte (CSV, JSON) als .tar.gz in ein frei wählbares Verzeichnis.

Ziel, Uhrzeit und Aufbewahrung stehen in den Einstellungen (Admin → Einstellungen → Backup) und gelten ohne Neustart.

Gesichert wird nur, wenn im Zielordner die Datei MARKER liegt. Fehlt sie (z. B. weil das Netzlaufwerk nicht
gemountet ist), wird nichts geschrieben, statt still auf die lokale Platte zu sichern.

Manuell ausführen:  docker exec kss-app python sicherung.py
"""
import io
import json
import re
import sqlite3
import tarfile
import threading
import time
from datetime import datetime
from pathlib import Path

MARKER = ".kss-backup-ziel"
PREFIX = "kss-backup-"
STANDARD = {"backup_ziel": "/mnt/kss-backup", "backup_zeit": "03:00", "backup_tage": "30"}
VERSUCHE = 3              # je Tag, falls das Netzlaufwerk kurz weg ist
PAUSE_S = 10 * 60         # zwischen zwei Versuchen
_sperre = threading.Lock()  # nie zwei Sicherungen gleichzeitig (Zeitplan + „Jetzt sichern“)


def pruefe_einstellungen(ziel, zeit, tage):
    """Normalisierte Werte oder ValueError mit verständlichem Text."""
    ziel = (ziel or "").strip().rstrip("/") or "/"
    if not ziel.startswith("/") or ".." in Path(ziel).parts:
        raise ValueError("Backup-Ziel: bitte einen absoluten Pfad angeben, z. B. /mnt/kss-backup")
    zeit = (zeit or "").strip()
    if zeit:
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", zeit)
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            raise ValueError("Backup-Uhrzeit: bitte als HH:MM angeben, z. B. 03:00 (leer = aus)")
        zeit = f"{int(m[1]):02d}:{m[2]}"
    try:
        tage = int(str(tage).strip())
    except ValueError:
        raise ValueError("Aufbewahrung: bitte eine Zahl von Tagen angeben") from None
    if not 1 <= tage <= 3650:
        raise ValueError("Aufbewahrung: 1 bis 3650 Tage")
    return ziel, zeit, str(tage)


def ziel_status(ziel):
    p = Path(ziel)
    if not p.is_dir():
        return {"ok": False, "text": f"Ordner {ziel} gibt es im Container nicht (Laufwerk eingebunden?)"}
    if not (p / MARKER).exists():
        return {"ok": False, "kann_einrichten": True,
                "text": f"In {ziel} fehlt die Kennungsdatei {MARKER} – Netzlaufwerk gemountet? "
                        "Falls ja: „Als Backup-Ziel einrichten“."}
    return {"ok": True, "text": f"{ziel} ist bereit"}


def ziel_einrichten(ziel):
    p = Path(ziel)
    if not p.is_dir():
        raise RuntimeError(f"Ordner {ziel} gibt es im Container nicht")
    (p / MARKER).write_text("Backup-Ziel der KSS-App. Nicht löschen – ohne diese Datei wird nicht gesichert.\n")


def sichern(db_pfad, ziel, tage, exporte):
    """Erstellt eine Sicherung und löscht alte. exporte(con) -> {dateiname: bytes} für lesbare Zusatzdateien."""
    with _sperre:
        ziel = Path(ziel)
        if not (ziel / MARKER).exists():
            raise RuntimeError(f"{ziel}/{MARKER} fehlt – ist das Backup-Laufwerk gemountet?")
        stempel = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        datei = ziel / f"{PREFIX}{stempel}.tar.gz"
        tmp_db = Path(db_pfad).with_name("backup-tmp.db")
        tmp_db.unlink(missing_ok=True)
        # Konsistente Kopie über die SQLite-Backup-API (funktioniert auch, während die App schreibt)
        quelle, kopie = sqlite3.connect(db_pfad), sqlite3.connect(tmp_db)
        try:
            quelle.backup(kopie)
        finally:
            kopie.close()
            quelle.close()
        try:
            con = sqlite3.connect(tmp_db)
            con.row_factory = sqlite3.Row
            try:
                zusatz = exporte(con)
            finally:
                con.close()
            teil = datei.with_name(datei.name + ".partial")
            with tarfile.open(teil, "w:gz") as tar:
                tar.add(tmp_db, arcname="kss.db")
                for name, daten in zusatz.items():
                    info = tarfile.TarInfo(name)
                    info.size, info.mtime = len(daten), int(time.time())
                    tar.addfile(info, io.BytesIO(daten))
            teil.rename(datei)
        finally:
            tmp_db.unlink(missing_ok=True)
        geloescht = aufraeumen(ziel, int(tage))
        groesse = datei.stat().st_size
        (ziel / "letztes-backup.txt").write_text(
            f"{datetime.now().isoformat(timespec='seconds')}  {datei.name}  {groesse} Bytes\n")
        return {"datei": datei.name, "groesse": groesse, "geloescht": geloescht}


def aufraeumen(ziel, tage):
    grenze = time.time() - tage * 86400
    weg = []
    for f in Path(ziel).glob(f"{PREFIX}*"):
        if f.stat().st_mtime < grenze:
            f.unlink()
            weg.append(f.name)
    return weg


def starte_zeitplan(lade, ausfuehren, melde_fehler):
    """Hintergrund-Thread: prüft jede halbe Minute, ob die Tagessicherung fällig ist.
    lade() -> Einstellungen (dict, inkl. backup_tag = Datum der letzten erfolgreichen Sicherung),
    ausfuehren() führt sie aus, melde_fehler(text) nach dem letzten Fehlversuch des Tages."""
    versuche = {"tag": None, "anzahl": 0, "zuletzt": 0.0}

    def schleife():
        while True:
            time.sleep(30)
            try:
                e = lade()
                zeit = e.get("backup_zeit") or ""
                jetzt = datetime.now()
                heute = jetzt.date().isoformat()
                if not zeit or jetzt.strftime("%H:%M") < zeit or e.get("backup_tag") == heute:
                    continue
                if versuche["tag"] != heute:
                    versuche.update(tag=heute, anzahl=0, zuletzt=0.0)
                if versuche["anzahl"] >= VERSUCHE or time.time() - versuche["zuletzt"] < PAUSE_S:
                    continue
                versuche["anzahl"] += 1
                versuche["zuletzt"] = time.time()
                try:
                    ausfuehren()
                except Exception as err:  # noqa: BLE001
                    text = f"Backup fehlgeschlagen (Versuch {versuche['anzahl']}/{VERSUCHE}): {err}"
                    print(text, flush=True)
                    if versuche["anzahl"] >= VERSUCHE:
                        melde_fehler(str(err))
            except Exception as err:  # noqa: BLE001 – der Zeitplan darf nie sterben
                print(f"Backup-Zeitplan: {err!r}", flush=True)

    threading.Thread(target=schleife, name="backup", daemon=True).start()


if __name__ == "__main__":
    import server
    print(server.backup_ausfuehren("manuell (Kommandozeile)"))
