"""Excel-Jahresbericht: ein Übersichtsblatt und ein Blatt pro Maschine (Layout nach Skizze)."""
import io
import re
import zipfile
from copy import copy
from datetime import date

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, SpreadsheetDrawing, TwoCellAnchor
from openpyxl.drawing.geometry import Point2D, PositiveSize2D, Transform2D
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.pagebreak import Break
from PIL import Image as PILImage
from PIL import ImageChops

STERNE = ["☆☆☆☆☆", "★☆☆☆☆", "★★☆☆☆", "★★★☆☆", "★★★★☆", "★★★★★"]
# Schrift mit Stern-Zeichen festlegen: ohne Angabe nimmt PlanMaker „Basic Sans“, die keine Sterne hat.
# Die Zahl dahinter bleibt auch lesbar, wo die Schrift fehlt.
STERN_FONT = Font(name="DejaVu Sans", color="E0A100")
# Grundschrift: Arial gibt es unter Windows überall, Linux ersetzt sie durch Liberation Sans.
# Calibri (Standard von openpyxl) fehlt unter Linux, PlanMaker nimmt dann eine Ersatzschrift.
SCHRIFT = "Arial"


def _zusatz(m):
    """„Wasser-Aufhärter: 2,5 l“ oder None."""
    if not m.get("zusatz"):
        return None
    menge = f"{m['zusatz_menge']:g}".replace(".", ",") if m.get("zusatz_menge") is not None else "?"
    return f"{m['zusatz']}: {menge} {m.get('zusatz_einheit') or ''}".strip()


def _sterne(optik):
    return None if optik is None else f"{STERNE[optik]} ({optik})"

AKZENT = "0B6E99"
KOPF_FILL = PatternFill("solid", fgColor=AKZENT)
KOPF_FONT = Font(bold=True, color="FFFFFF")
ZEBRA_FILL = PatternFill("solid", fgColor="F1F5F8")
# Ampel errechnete Konzentration: Füllung und Schriftfarbe (Excel-Standardfarben „gut/neutral/schlecht“)
AMPEL = {
    "rot": (PatternFill("solid", fgColor="FFC7CE"), "9C0006"),
    "gelb": (PatternFill("solid", fgColor="FFEB9C"), "9C5700"),
    "gruen": (PatternFill("solid", fgColor="C6EFCE"), "006100"),
}
WARN_FONT = Font(bold=True, color="B42318")
BLOCK_FILL = PatternFill("solid", fgColor="EEF4F8")
FUSS_FILL = PatternFill("solid", fgColor="E6E9EC")
DUENN = Side(style="thin", color="C9D2DA")
RAHMEN = Border(left=DUENN, right=DUENN, top=DUENN, bottom=DUENN)
MITTE = Alignment(horizontal="center", vertical="center", wrap_text=True)

# Tabelle auf den Maschinenblättern: (Überschrift, Breite)
MASCHINEN_SPALTEN = [
    ("Datum", 16), ("Grund", 24), ("Ausführende\nFachkraft", 18), ("Konz. gemessen\n(Refraktometer)", 15),
    ("Konz. errechnet\n(%)", 14), ("Nitrit\n(mg/l)", 10), ("pH", 8), ("Wasserhärte\n(°dH)", 12),
    ("Optik\n(0–5)", 13), ("Zusatz", 20), ("Bemerkung", 26),
]


def ampel(konz, grenzen):
    """'rot', 'gelb' oder 'gruen' für die errechnete Konzentration, None ohne Wert."""
    a = grenzen.get("ampel")
    if konz is None or not a:
        return None
    if konz < a["rot_unter"] or konz >= a["rot_ab"]:
        return "rot"
    if konz < a["gelb_unter"] or konz > a["gruen_bis"]:
        return "gelb"
    return "gruen"


def _ampel_zelle(c, konz, grenzen):
    stufe = ampel(konz, grenzen)
    if stufe:
        fill, farbe = AMPEL[stufe]
        c.fill, c.font = fill, Font(bold=True, color=farbe)
    else:
        c.font = Font(bold=True)


def _rot(c):
    """Kräftiges Ampel-Rot für Grenzwertverletzungen (Nitrit, pH)."""
    fill, farbe = AMPEL["rot"]
    c.fill, c.font = fill, Font(bold=True, color=farbe)


def _nitrit_warn(m, grenzen):
    return m["nitrit"] is not None and m["nitrit"] >= grenzen["nitrit"]


def _ph_warn(m, grenzen):
    return m["ph"] is not None and not (grenzen["ph_min"] <= m["ph"] <= grenzen["ph_max"])


def _blattname(text, vergeben):
    name = re.sub(r"[\[\]:*?/\\]", "-", text).strip()[:31] or "Maschine"
    basis, n = name, 2
    while name.lower() in vergeben:
        name = f"{basis[:28]}~{n}"
        n += 1
    vergeben.add(name.lower())
    return name


EMU_PRO_PX = 9525
XDR_NS = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"


def _ohne_rand(daten):
    """Schneidet leeren (transparenten oder weißen) Rand ab, damit das Logo nicht winzig wirkt."""
    bild = PILImage.open(io.BytesIO(daten)).convert("RGBA")
    weiss = PILImage.new("RGBA", bild.size, (255, 255, 255, 255))
    flach = PILImage.alpha_composite(weiss, bild).convert("RGB")
    maske = ImageChops.difference(flach, weiss.convert("RGB")).convert("L").point(lambda v: 255 if v > 12 else 0)
    box = maske.getbbox()
    if box:
        rand = 4
        bild = bild.crop((max(box[0] - rand, 0), max(box[1] - rand, 0),
                          min(box[2] + rand, bild.width), min(box[3] + rand, bild.height)))
    buf = io.BytesIO()
    bild.save(buf, "PNG")
    return buf.getvalue(), bild.size


def _logo(daten, max_b, max_h):
    """Bild für openpyxl, proportional in max_b × max_h Pixel eingepasst."""
    if not daten:
        return None
    try:
        daten, (b, h) = _ohne_rand(daten)
    except Exception:  # noqa: BLE001 – kaputtes Bild einfach weglassen
        return None
    faktor = min(max_b / b, max_h / h, 1)
    img = XLImage(io.BytesIO(daten))
    img.width, img.height = max(int(b * faktor), 1), max(int(h * faktor), 1)
    return img


def _spalte_px(ws, spalte):
    breite = ws.column_dimensions[get_column_letter(spalte)].width or 8.43
    return int(breite * 7 + 5)


def _zeile_px(ws, zeile):
    return int((ws.row_dimensions[zeile].height or 15) * 96 / 72)


def _zelle(pos, groesse):
    """Zelle (1-basiert) und Versatz in px für eine absolute Position in px."""
    zelle = 1
    while pos >= groesse(zelle):
        pos -= groesse(zelle)
        zelle += 1
    return zelle, pos


def _marker(ws, x, y):
    s, off_s = _zelle(x, lambda n: _spalte_px(ws, n))
    z, off_z = _zelle(y, lambda n: _zeile_px(ws, n))
    return AnchorMarker(col=s - 1, colOff=int(off_s * EMU_PRO_PX), row=z - 1, rowOff=int(off_z * EMU_PRO_PX))


def _bild_einfuegen(ws, img, x, y):
    """Bild an der absoluten Position x/y (px) einfügen, so wie Excel und PlanMaker es schreiben:
    Zwei-Zellen-Anker plus Position und Größe im Bild. Mit dem Ein-Zellen-Anker, den openpyxl sonst
    nutzt, zeigt SoftMaker PlanMaker das Bild nicht oder klein in der Ecke A1."""
    anker = TwoCellAnchor(editAs="oneCell", _from=_marker(ws, x, y),
                          to=_marker(ws, x + img.width, y + img.height))
    bild = SpreadsheetDrawing()._picture_frame(len(ws._images) + 1)
    bild.spPr.xfrm = Transform2D(
        off=Point2D(x=x * EMU_PRO_PX, y=y * EMU_PRO_PX),
        ext=PositiveSize2D(cx=img.width * EMU_PRO_PX, cy=img.height * EMU_PRO_PX),
    )
    anker.pic = bild
    img.anchor = anker
    ws.add_image(img)


def _kopfzeile(ws, zeile, spalten):
    for i, (titel, breite) in enumerate(spalten, start=1):
        c = ws.cell(zeile, i, titel)
        c.fill, c.font, c.alignment, c.border = KOPF_FILL, KOPF_FONT, MITTE, RAHMEN
        ws.column_dimensions[get_column_letter(i)].width = breite
    ws.row_dimensions[zeile].height = 46


TITEL = "Kühlschmiermittel Dokumentation"

# Druckseite: A4 quer. Maße in Punkt (1 pt = 1/72 Zoll, 1 px = 0,75 pt).
SEITE_B, SEITE_H = 841.9, 595.3
RAND_LR, RAND_O, RAND_U = 0.4, 0.4, 0.5          # Zoll
KOPF_PT = 26 + 15 + 6 * 18 + 15 + 46             # Titel, Leerzeile, Maschinendaten, Leerzeile, Tabellenkopf
FUSS_PT = 8 + 22                                 # Abstand + Fußzeile
ZEILEN_PT = 13.5                                 # Höhe je Textzeile in einer Messungszeile


def _firmentext(firma):
    return " · ".join(x for x in [firma.get("firma_name", "")] +
                      [z.strip() for z in firma.get("firma_anschrift", "").splitlines()] if x.strip())


def _fusszeile(ws, zeile, anzahl_spalten, firma):
    text = _firmentext(firma)
    ws.row_dimensions[zeile].height = 22
    if not text:
        return
    ws.merge_cells(start_row=zeile, start_column=1, end_row=zeile, end_column=anzahl_spalten)
    c = ws.cell(zeile, 1, text)
    c.fill, c.alignment, c.font = FUSS_FILL, MITTE, Font(size=9, color="333333")


def _seite(ws, titelzeilen=None):
    """A4 quer, auf Seitenbreite eingepasst."""
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    if titelzeilen:
        ws.print_title_rows = titelzeilen
    ws.page_margins.left = ws.page_margins.right = RAND_LR
    ws.page_margins.top, ws.page_margins.bottom = RAND_O, RAND_U
    ws.page_margins.header, ws.page_margins.footer = 0.2, 0.25
    ws.oddFooter.right.text = "Seite &P von &N"
    ws.oddFooter.right.size = 8


def _zeilenhoehe(werte, spalten):
    """Höhe einer Messungszeile nach der Zahl der Textzeilen in den umbrechenden Spalten (eher zu hoch
    geschätzt, damit eine Seite nie überläuft)."""
    zeilen = 1
    for (titel, breite), w in zip(spalten, werte):
        if isinstance(w, str) and w:
            pro_zeile = max(int(breite * 0.9), 1)
            n = sum(-(-len(teil) // pro_zeile) or 1 for teil in w.split("\n"))
            zeilen = max(zeilen, n)
    return max(18, zeilen * ZEILEN_PT + 4)


def _maschinen_kopf(ws, r0, zeitraum, maschine, firmenlogo, kss_logo):
    """Kopf einer Druckseite ab Zeile r0: Titel, Maschinendaten, Logos, Tabellenkopf. Gibt die Zeile
    des Tabellenkopfs zurück."""
    ws.cell(r0, 1, f"{TITEL} {zeitraum}").font = Font(bold=True, size=16, color=AKZENT)
    ws.row_dimensions[r0].height = 26
    ws.row_dimensions[r0 + 1].height = 15

    kss = " ".join(x for x in (maschine.get("kss_hersteller"), maschine.get("kss_name")) if x) or "–"
    if maschine.get("refraktometer_faktor"):
        kss += f"  (Refraktometerwert {maschine['refraktometer_faktor']:g})".replace(".", ",")
    tank = f"{maschine['tank_liter']:g} l".replace(".", ",") if maschine.get("tank_liter") else "–"
    zeilen = [
        ("Maschine", maschine["name"]), ("Arbeitsplatz", maschine["arbeitsplatz"]),
        ("Hersteller", maschine.get("hersteller") or "–"), ("Tankinhalt", tank),
        ("Kühlschmierstoff", kss), ("Zuständig", maschine.get("fachkraft_name") or "–"),
    ]
    oben, unten = r0 + 2, r0 + 2 + len(zeilen) - 1
    for i, (label, wert) in enumerate(zeilen, start=oben):
        ws.cell(i, 1, label).font = Font(bold=True, color="5D6B78")
        ws.merge_cells(start_row=i, start_column=2, end_row=i, end_column=5)
        ws.cell(i, 2, wert).font = Font(bold=label in ("Maschine", "Arbeitsplatz"))
        for s in range(1, 6):
            c = ws.cell(i, s)
            c.fill = BLOCK_FILL
            c.border = Border(left=DUENN if s == 1 else None, right=DUENN if s == 5 else None,
                              top=DUENN if i == oben else None, bottom=DUENN if i == unten else None)
        ws.row_dimensions[i].height = 18
    ws.row_dimensions[unten + 1].height = 15
    kopf = unten + 2
    _kopfzeile(ws, kopf, MASCHINEN_SPALTEN)

    # Logos oben rechts, rechtsbündig untereinander (Maße so, wie sie in PlanMaker von Hand
    # zurechtgerückt wurden): Firmenlogo bis 200 × 115 px, KSS-Lieferant bis 205 × 50 px
    # auf Höhe der Maschinendaten. Position relativ zum Seitenanfang r0.
    y0 = sum(_zeile_px(ws, n) for n in range(1, r0))
    rechts = sum(_spalte_px(ws, n) for n in range(1, len(MASCHINEN_SPALTEN) + 1)) - 82   # 82 px vor Tabellenende
    img = _logo(firmenlogo, 200, 115)
    if img:
        _bild_einfuegen(ws, img, rechts - img.width, y0 + 7)
    img = _logo(kss_logo, 205, 50)
    if img:
        _bild_einfuegen(ws, img, rechts - img.width, y0 + 162 - img.height // 2)
    return kopf


def _messungszeile(ws, z, n, m, grenzen):
    werte = [
        date.fromisoformat(m["datum"]), m["grund"], m["fachkraft"], m["brix"], m["konzentration"],
        m["nitrit"], m["ph"], m["wasserhaerte"], _sterne(m["optik"]), _zusatz(m),
        m["bemerkung"] or None,
    ]
    for s, w in enumerate(werte, start=1):
        c = ws.cell(z, s, w)
        c.border = RAHMEN
        c.alignment = Alignment(vertical="center", wrap_text=s in (2, 3, 10, 11),
                                horizontal="center" if s in (1, 9) else None)
        if n % 2:
            c.fill = ZEBRA_FILL
    ws.cell(z, 1).number_format = "DD.MM.YYYY"
    for s, fmt in ((4, "0.0#"), (5, "0.00"), (6, "0.0#"), (7, "0.0#"), (8, "0.0#")):
        ws.cell(z, s).number_format = fmt
    _ampel_zelle(ws.cell(z, 5), m["konzentration"], m.get("grenzen") or grenzen)
    ws.cell(z, 9).font = STERN_FONT
    if _nitrit_warn(m, m.get("grenzen") or grenzen):
        _rot(ws.cell(z, 6))
    if _ph_warn(m, m.get("grenzen") or grenzen):
        _rot(ws.cell(z, 7))
    ws.row_dimensions[z].height = _zeilenhoehe(werte, MASCHINEN_SPALTEN)


def maschinen_blatt(ws, zeitraum, maschine, messungen, firma, firmenlogo, kss_logo, grenzen):
    """Ein Blatt pro Maschine. Die Seiten werden selbst umbrochen, damit jede Druckseite Kopf
    (Titel, Maschinendaten, Logos, Tabellenkopf) und Fußzeile trägt – auch im PDF und in PlanMaker.
    Die Wiederholungszeilen von Excel würden die Logos nicht mitnehmen."""
    for i, (_, breite) in enumerate(MASCHINEN_SPALTEN, start=1):
        ws.column_dimensions[get_column_letter(i)].width = breite
    # Auf Seitenbreite einpassen lassen; den Maßstab nur schätzen, um die Zeilen je Seite zu planen.
    # Die Programme rechnen Spalten etwas breiter als diese Schätzung, verkleinern also stärker:
    # dann bleibt eher Platz übrig, eine Seite läuft nicht über.
    _seite(ws)
    ws.sheet_view.showGridLines = False
    breite_pt = sum(_spalte_px(ws, n) for n in range(1, len(MASCHINEN_SPALTEN) + 1)) * 0.75
    skala = min(1.0, (SEITE_B - 2 * RAND_LR * 72) / breite_pt)
    platz = (SEITE_H - (RAND_O + RAND_U) * 72) / skala * 0.95 - KOPF_PT - FUSS_PT

    r0, n = 1, 0
    while True:
        z = _maschinen_kopf(ws, r0, zeitraum, maschine, firmenlogo, kss_logo) + 1
        if not messungen:
            ws.merge_cells(start_row=z, start_column=1, end_row=z, end_column=len(MASCHINEN_SPALTEN))
            ws.cell(z, 1, f"Keine Messungen ({zeitraum})").alignment = MITTE
            z += 1
        belegt = 0
        while n < len(messungen):
            _messungszeile(ws, z, n, messungen[n], grenzen)
            hoehe = ws.row_dimensions[z].height
            if belegt and belegt + hoehe > platz:
                # passt nicht mehr: Zeile wieder leeren und auf der nächsten Seite schreiben
                for s in range(1, len(MASCHINEN_SPALTEN) + 1):
                    ws.cell(z, s).value = None
                    ws.cell(z, s).style = "Normal"
                ws.row_dimensions[z].height = None
                break
            belegt += hoehe
            z += 1
            n += 1
        ws.row_dimensions[z].height = 8
        _fusszeile(ws, z + 1, len(MASCHINEN_SPALTEN), firma)
        if n >= len(messungen):
            break
        ws.row_breaks.append(Break(id=z + 1))
        r0 = z + 2


UEBERSICHT_SPALTEN = [
    ("Datum", 12.5), ("Arbeitsplatz", 14), ("Maschine", 20), ("KSS", 20), ("Ausführende\nFachkraft", 18), ("Grund", 24),
    ("Konz. gemessen", 13), ("Refrakto-\nmeterwert", 11), ("Konz. errechnet (%)", 14), ("Nitrit (mg/l)", 11),
    ("pH", 8), ("Wasserhärte (°dH)", 12), ("Optik (0–5)", 13), ("Zusatz", 22), ("Bemerkung", 30), ("Warnungen", 34),
]


def uebersicht_blatt(ws, zeitraum, messungen, firma, grenzen):
    # Titel und Tabellenkopf wiederholen sich auf jeder Druckseite, die Anschrift steht im Seitenfuß
    _seite(ws, "1:3")
    text = _firmentext(firma)
    if text:
        ws.oddFooter.center.text = text.replace("&", "&&")
        ws.oddFooter.center.size = 8
    ws["A1"] = f"{TITEL} {zeitraum} – alle Maschinen"
    ws["A1"].font = Font(bold=True, size=16, color=AKZENT)
    ws.row_dimensions[1].height = 26
    _kopfzeile(ws, 3, UEBERSICHT_SPALTEN)
    z = 4
    for n, m in enumerate(sorted(messungen, key=lambda x: (x["datum"], x["id"]))):
        werte = [
            date.fromisoformat(m["datum"]), m["arbeitsplatz"], m["maschine_name"], m["kss_name"], m["fachkraft"],
            m["grund"], m["brix"], m["refraktometer_faktor"], m["konzentration"], m["nitrit"], m["ph"],
            m["wasserhaerte"], _sterne(m["optik"]), _zusatz(m), m["bemerkung"] or None,
            " | ".join(m["warnungen"]) or None,
        ]
        for s, w in enumerate(werte, start=1):
            c = ws.cell(z, s, w)
            c.border = RAHMEN
            if n % 2:
                c.fill = ZEBRA_FILL
        ws.cell(z, 1).number_format = "DD.MM.YYYY"
        for s, fmt in ((7, "0.0#"), (8, "0.0##"), (9, "0.00"), (10, "0.0#"), (11, "0.0#"), (12, "0.0#")):
            ws.cell(z, s).number_format = fmt
        _ampel_zelle(ws.cell(z, 9), m["konzentration"], m.get("grenzen") or grenzen)
        ws.cell(z, 13).font = STERN_FONT
        ws.cell(z, 13).alignment = Alignment(horizontal="center")
        if _nitrit_warn(m, m.get("grenzen") or grenzen):
            _rot(ws.cell(z, 10))
        if _ph_warn(m, m.get("grenzen") or grenzen):
            _rot(ws.cell(z, 11))
        if m["warnungen"]:
            ws.cell(z, 16).font = WARN_FONT
        z += 1
    if z > 4:
        ws.auto_filter.ref = f"A3:{get_column_letter(len(UEBERSICHT_SPALTEN))}{z - 1}"
    ws.freeze_panes = "A4"


def erstelle(zeitraum, maschinen, messungen, firma, logos, grenzen, uebersicht=True):
    """xlsx als bytes. logos: {"firma": bytes, "kss:<id>": bytes}.
    Ohne Übersicht (Bericht einer einzelnen Maschine) gibt es nur die Maschinenblätter."""
    wb = Workbook()
    vergeben = set()
    if uebersicht:
        uebersicht_blatt(wb.active, zeitraum, messungen, firma, grenzen)
        wb.active.title = "Übersicht"
        vergeben.add("übersicht")
    for n, m in enumerate(maschinen):
        eigene = [x for x in messungen if x["maschine_id"] == m["id"]]
        eigene.sort(key=lambda x: (x["datum"], x["id"]))
        ws = wb.active if not uebersicht and n == 0 else wb.create_sheet()
        ws.title = _blattname(m["arbeitsplatz"], vergeben)
        maschinen_blatt(ws, zeitraum, m, eigene, firma, logos.get("firma"),
                        logos.get(f"kss:{m['kss_id']}") if m.get("kss_id") else None, grenzen)
    wb.properties.title = (f"KSS-Messungen {zeitraum}" if uebersicht or len(maschinen) != 1
                           else f"KSS-Messungen {zeitraum} – {maschinen[0]['arbeitsplatz']}")
    wb.properties.creator = "KSS-App"
    _grundschrift(wb)
    buf = io.BytesIO()
    wb.save(buf)
    return _mit_xdr_praefix(buf.getvalue())


def _grundschrift(wb):
    """Alle Zellen auf die Grundschrift setzen, außer den Sternen (eigene Schrift mit Stern-Zeichen)."""
    for ws in wb.worksheets:
        for zeile in ws.iter_rows():
            for c in zeile:
                if c.font.name != STERN_FONT.name:
                    f = copy(c.font)
                    f.name = SCHRIFT
                    c.font = f


def _mit_xdr_praefix(xlsx):
    """Nacharbeit an der fertigen Datei: Standardschrift ersetzen und Zeichnungen mit dem Präfix xdr:
    schreiben, wie Excel und PlanMaker es tun. openpyxl nutzt
    einen Standard-Namensraum ohne Präfix; formal gleichwertig, aber PlanMaker liest dann Lage
    und Größe der Bilder nicht."""
    rein = zipfile.ZipFile(io.BytesIO(xlsx))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as raus:
        for info in rein.infolist():
            daten = rein.read(info)
            if re.fullmatch(r"xl/drawings/drawing\d+\.xml", info.filename):
                xml = daten.decode("utf-8")
                xml = xml.replace(f'xmlns="{XDR_NS}"', f'xmlns:xdr="{XDR_NS}"')
                xml = re.sub(r"<(/?)([A-Za-z]\w*)(?=[\s/>])", r"<\1xdr:\2", xml)
                daten = xml.encode("utf-8")
            elif info.filename == "xl/styles.xml":
                # Standardschrift (leere Zellen, Formatvorlage „Standard“) ebenfalls auf die Grundschrift
                daten = (daten.replace(b'<name val="Calibri"', f'<name val="{SCHRIFT}"'.encode())
                         .replace(b'<scheme val="minor"/>', b"").replace(b'<scheme val="minor" />', b""))
            raus.writestr(info, daten)
    return buf.getvalue()
