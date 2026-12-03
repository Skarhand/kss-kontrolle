"""Anmeldung: Passwort-Hashes, Tokens, Zwei-Faktor (TOTP), Sperre bei Fehlversuchen und Mailversand."""
import base64
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import ssl
import struct
import threading
import time
from email.message import EmailMessage
from urllib.parse import quote

PBKDF2_ITER = 600_000
PASSWORT_MIN = 10
SITZUNG_TAGE = 30
INAKTIV_MINUTEN = 180  # ohne Anfrage an den Server so lange angemeldet bleiben
RESET_MINUTEN = 60


def hash_passwort(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, PBKDF2_ITER)
    return f"pbkdf2_sha256${PBKDF2_ITER}${salt.hex()}${h.hex()}"


def pruefe_passwort(pw, gespeichert):
    try:
        algo, n, salt, soll = gespeichert.split("$")
    except (AttributeError, ValueError):
        return False
    if algo != "pbkdf2_sha256":
        return False
    ist = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(n))
    return hmac.compare_digest(ist.hex(), soll)


def passwort_fehler(pw, pw2=None):
    """Fehlertext oder None, wenn das Passwort taugt."""
    if pw2 is not None and pw != pw2:
        return "Die Passwörter stimmen nicht überein"
    if len(pw or "") < PASSWORT_MIN:
        return f"Das Passwort muss mindestens {PASSWORT_MIN} Zeichen lang sein"
    return None


def einmal_passwort():
    """Gut lesbares Einmal-Passwort (ohne 0/O, 1/l/I), z. B. „Kx7m-Pq4t-Rz9w“."""
    zeichen = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(zeichen) for _ in range(4)) for _ in range(3))


# ---------- Zwei-Faktor: zeitbasierte Einmal-Codes (TOTP, RFC 6238) für Authenticator-Apps ----------

TOTP_SEKUNDEN = 30
ZWISCHEN_MINUTEN = 5  # Zeit zwischen Passwort und Code-Eingabe


def totp_geheimnis():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _totp(geheimnis, schritt):
    schluessel = base64.b32decode(geheimnis + "=" * (-len(geheimnis) % 8))
    h = hmac.new(schluessel, struct.pack(">Q", schritt), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_pruefen(geheimnis, code, letzter_schritt=0):
    """Zeitschritt des passenden Codes oder None. Erlaubt ±1 Schritt Uhrabweichung; ein bereits
    benutzter Schritt (letzter_schritt) zählt nicht noch einmal."""
    code = re.sub(r"\D", "", code or "")
    if len(code) != 6 or not geheimnis:
        return None
    jetzt = int(time.time()) // TOTP_SEKUNDEN
    for schritt in (jetzt - 1, jetzt, jetzt + 1):
        if schritt > (letzter_schritt or 0) and hmac.compare_digest(_totp(geheimnis, schritt), code):
            return schritt
    return None


def totp_uri(geheimnis, konto, aussteller="KSS-Messung"):
    return (f"otpauth://totp/{quote(aussteller)}:{quote(konto)}?secret={geheimnis}"
            f"&issuer={quote(aussteller)}&digits=6&period={TOTP_SEKUNDEN}")


def notfall_codes(anzahl=10):
    """Einmal nutzbare Ersatzcodes, z. B. „k7m2-x9pq“, falls das Handy fehlt."""
    zeichen = "abcdefghjkmnpqrstuvwxyz23456789"
    return ["-".join("".join(secrets.choice(zeichen) for _ in range(4)) for _ in range(2)) for _ in range(anzahl)]


def notfall_hash(code):
    return hashlib.sha256(re.sub(r"[^a-z0-9]", "", (code or "").lower()).encode()).hexdigest()


def neues_token():
    return secrets.token_urlsafe(32)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Bremse:
    """Sperrt einen Schlüssel (z. B. Benutzername) nach zu vielen Fehlversuchen."""

    def __init__(self, max_versuche=8, fenster_s=15 * 60):
        self.max = max_versuche
        self.fenster = fenster_s
        self.versuche = {}
        self.lock = threading.Lock()

    def _aktuell(self, key):
        grenze = time.time() - self.fenster
        liste = [t for t in self.versuche.get(key, []) if t > grenze]
        self.versuche[key] = liste
        return liste

    def gesperrt(self, key):
        with self.lock:
            return len(self._aktuell(key)) >= self.max

    def fehler(self, key):
        with self.lock:
            self._aktuell(key).append(time.time())

    def reset(self, key):
        with self.lock:
            self.versuche.pop(key, None)


# ---------- Mail ----------

# Funktion, die die Mail-Einstellungen aus der App liefert (dict) oder None – dann gilt die .env
MAIL_QUELLE = None


def mail_config():
    if MAIL_QUELLE:
        try:
            c = MAIL_QUELLE()
        except Exception as e:  # noqa: BLE001
            print(f"Mail-Einstellungen konnten nicht gelesen werden, nutze .env: {e!r}", flush=True)
            c = None
        if c and c.get("host"):
            return c
    return env_mail_config()


def env_mail_config():
    return {
        "host": os.environ.get("SMTP_HOST", "").strip(),
        "port": int(os.environ.get("SMTP_PORT") or 587),
        "user": os.environ.get("SMTP_USER", "").strip(),
        "passwort": os.environ.get("SMTP_PASSWORD", ""),
        "absender": os.environ.get("SMTP_FROM", "").strip() or os.environ.get("SMTP_USER", "").strip(),
        "tls": os.environ.get("SMTP_TLS", "starttls").strip().lower(),  # starttls | ssl | none
    }


def mail_eingerichtet():
    c = mail_config()
    return bool(c["host"] and c["absender"])


def sende_mail(an, betreff, text, anhaenge=(), antwort_an=None):
    """an: Adresse oder Liste; anhaenge: [(dateiname, bytes, mime-typ), ...]; antwort_an: Reply-To"""
    c = mail_config()
    msg = EmailMessage()
    msg["From"] = c["absender"]
    msg["To"] = an if isinstance(an, str) else ", ".join(an)
    msg["Subject"] = betreff
    if antwort_an:
        msg["Reply-To"] = antwort_an
    msg.set_content(text)
    for name, daten, mime in anhaenge:
        haupt, unter = mime.split("/", 1)
        msg.add_attachment(daten, maintype=haupt, subtype=unter, filename=name)
    with _verbinden(c) as smtp:
        smtp.send_message(msg)


def _verbinden(c):
    kontext = ssl.create_default_context()
    if c["tls"] == "ssl":
        smtp = smtplib.SMTP_SSL(c["host"], c["port"], context=kontext, timeout=20)
    else:
        smtp = smtplib.SMTP(c["host"], c["port"], timeout=20)
    try:
        if c["tls"] == "starttls":
            smtp.starttls(context=kontext)
        if c["user"]:
            smtp.login(c["user"], c["passwort"])
    except BaseException:
        smtp.close()
        raise
    return smtp


def mail_verbindung_testen(c):
    """Verbinden und anmelden, ohne etwas zu senden. Fehlertext oder None."""
    try:
        with _verbinden(c) as smtp:
            smtp.noop()
    except smtplib.SMTPAuthenticationError:
        return "Anmeldung abgelehnt: Benutzer oder Passwort falsch"
    except (OSError, smtplib.SMTPException) as e:
        return f"Keine Verbindung zu {c['host']}:{c['port']}: {getattr(e, 'strerror', None) or e}"
    return None
