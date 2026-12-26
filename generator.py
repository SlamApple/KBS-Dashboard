"""Test case generator: turns selected release-note items into draft test cases.

Template/rule based and deterministic - the output is a *draft* ("[ENTWURF]") that a tester must review.
Formats: Tosca/Jira import CSV (same layout as the existing exports) and a Word test specification
(same layout as the existing "Testfallspezifikationen": title, Jira key, Vorbedingung, Testschritte table).
Only the standard library is used (the .docx is written with zipfile).
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date
from xml.sax.saxutils import escape

PLAT_LABEL = {"ios": "iOS", "android": "Android"}
ASCII_MAP = {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss", "–": "-", "—": "-", "−": "-", "≥": ">=",
             "≤": "<=", "„": "'", "“": "'", "”": "'", "’": "'", "‘": "'", "\u00a0": " ", "→": "->", "×": "x", "°": " Grad"}

# concept id -> (navigation / precondition hint, check phrase)
HINTS = {
    "representative": ("Eine Vertretung ist eingerichtet (Vertreter und vertretene Person verfuegen jeweils ueber Zugangsdaten)", "Vertretungsfunktion"),
    "search": ("In der ePA sind durchsuchbare Dokumente vorhanden", "Suche"),
    "filter": ("In der ePA sind Dokumente mit unterschiedlichen Metadaten vorhanden", "Filter"),
    "consent": ("Der Benutzer ist in der ePA angemeldet und hat Zugriff auf die Einwilligungsverwaltung", "Einwilligungsverwaltung"),
    "legal": ("Die App ist gestartet", "rechtlichen Informationen"),
    "push": ("Push-Benachrichtigungen sind fuer die App auf dem Geraet zugelassen", "Benachrichtigungen"),
    "document": ("In der ePA sind Dokumente vorhanden bzw. koennen hochgeladen werden", "Dokumentenfunktion"),
    "export": ("In der ePA sind exportierbare Daten vorhanden", "Export"),
    "medication": ("In der ePA sind Medikationsdaten (E-Rezepte, Medikationsplan) vorhanden", "Medikamentenansicht"),
    "protocol": ("Im Aktionsprotokoll sind Protokolleintraege vorhanden", "Aktionsprotokoll"),
    "login": ("Die App ist installiert; der Benutzer verfuegt ueber gueltige Zugangsdaten", "Anmeldung bzw. Registrierung"),
    "onboarding": ("Die App wird erstmalig bzw. nach Zuruecksetzen gestartet", "Onboarding"),
    "offline": ("Das Geraet kann in den Flugmodus versetzt werden", "Offline-Verhalten"),
    "lei": ("Eine Leistungserbringerinstitution (LEI) ist in der ePA berechtigt", "Berechtigungsverwaltung"),
    "diga": ("Es liegen DiGA-Dokumente in der ePA vor", "DiGA-Dokumente"),
    "vaccination": ("Impfeintraege sind in der ePA vorhanden", "Impfpass"),
    "child": ("Eine Kinder- bzw. Muetterakte ist angelegt", "Kinder- bzw. Mutterakte"),
    "donation": ("Der Benutzer befindet sich im Bereich Sekundaerdatennutzung", "Datenspende"),
    "settings": ("Der Benutzer ist in der ePA angemeldet", "Profil und Einstellungen"),
    "ui_visual": ("Der betroffene Bildschirm kann ueber den regulaeren Navigationspfad geoeffnet werden", "Darstellung"),
    "accessibility": ("VoiceOver (iOS) bzw. TalkBack (Android) ist aktiviert", "Barrierefreiheit"),
    "inactivity": ("Die App ist angemeldet und wird laengere Zeit nicht benutzt", "Verhalten nach Inaktivitaet"),
    "crash": ("Die App ist installiert und angemeldet", "Stabilitaet der App"),
    "treatment": ("Ein Behandlungsfall mit Termin ist angelegt", "Behandlungsfaelle"),
    "links": ("Der betroffene Bildschirm kann ueber den regulaeren Navigationspfad geoeffnet werden", "Links bzw. Navigation"),
    "parity": ("Die App ist auf einem iOS- und einem Android-Geraet installiert", "Gleichverhalten von iOS und Android"),
}


def ascii_clean(s: str) -> str:
    s = (s or "").replace('"', "'").replace(";", ",")
    s = re.sub(r"\s+", " ", s).strip()
    for k, v in ASCII_MAP.items():
        s = s.replace(k, v)
    return s.encode("ascii", "replace").decode("ascii")


def sentence(s: str) -> str:
    s = (s or "").strip()
    return s if not s or s.endswith((".", "!", "?")) else s + "."


def _strip_tags(summary: str) -> str:
    t = re.sub(r"^(\s*\[[^\]]{1,40}\])+\s*", "", summary or "").strip()
    return t or (summary or "").strip()


def _platform_text(platforms: list[str]) -> str:
    p = [PLAT_LABEL[x] for x in ("ios", "android") if x in platforms]
    return " und ".join(p) if p else "iOS und Android"


def build_case(item: dict, conceptids: list[str], n: int) -> dict:
    """item: coverage item record; conceptids: ids of the concepts found in the item."""
    key, kind = item["key"], item["kind"]
    text = _strip_tags(item["summary"])
    plats = _platform_text(item["platforms"])
    hints = [HINTS[c] for c in conceptids if c in HINTS][:2]
    pre = [sentence(h[0]) for h in hints] or ["Die App ist installiert und der Benutzer ist angemeldet."]
    pre.append(f"Testgeraet: {plats}.")
    topic = ", ".join(h[1] for h in hints) or "betroffene Funktion"
    steps: list[tuple[str, str]] = []
    if kind == "closed":
        title = f"Fehlerkorrektur verifizieren - {text}"
        steps.append((f"Das urspruengliche Fehlerbild nachstellen: {text}", f"Das beschriebene Fehlverhalten tritt nicht mehr auf; die Funktion ({topic}) verhaelt sich wie spezifiziert."))
        steps.append(("Den Ablauf mit einem alternativen Testdatensatz bzw. in einem Grenzfall wiederholen (z. B. leerer Zustand, mehrere Eintraege).", "Das Ergebnis ist konsistent, es treten keine Folgefehler auf."))
        if len(item["platforms"]) > 1 or "parity" in conceptids:
            steps.append(("Denselben Ablauf auf der jeweils anderen Plattform (iOS/Android) durchfuehren und die Darstellung vergleichen.", "Verhalten und Darstellung sind auf beiden Plattformen gleich."))
        steps.append(("Direkt benachbarte Funktionen im selben Bereich kurz pruefen (Regression).", "Die benachbarten Funktionen sind unveraendert funktionsfaehig."))
    elif kind == "open":
        st = f" (Status laut Release Notes: {item['openStatus']})" if item.get("openStatus") else ""
        title = f"Bekannten Fehler pruefen - {text}"
        steps.append((f"Das bekannte Fehlerbild gemaess Ticket nachstellen: {text}", f"Der aktuelle Stand{st} wird bestaetigt; Auswirkung und ggf. Workaround sind dokumentiert."))
        steps.append(("Pruefen, ob der Fehler die Kernablaeufe des Bereichs blockiert (Smoke-Relevanz).", "Die Kernablaeufe sind weiterhin nutzbar oder die Blockade ist als Defect bewertet."))
        if len(item["platforms"]) > 1:
            steps.append(("Verhalten auf der jeweils anderen Plattform (iOS/Android) gegenpruefen.", "Das Verhalten ist auf beiden Plattformen identisch beschrieben."))
    else:  # feature / optimisation
        title = f"Neue bzw. geaenderte Funktion verifizieren - {text}"
        note = f" Laut Release Notes: {item['notes']}" if item.get("notes") else ""
        steps.append((f"Die Funktion gemaess Ticket {key} aufrufen: {text}.{note}", "Die Aenderung ist wie in den Release Notes beschrieben wirksam."))
        steps.append(("Die bisherige Kernfunktionalitaet des Bereichs durchlaufen (Regression).", "Die bisherige Funktionalitaet ist unveraendert."))
        steps.append(("Fehlerfall bzw. Grenzfall ausloesen (z. B. fehlende Berechtigung, leere Daten).", "Die App reagiert mit einer verstaendlichen Meldung und bleibt stabil."))
    return {"n": n, "key": key, "kind": kind, "area": item.get("area", ""), "title": f"[ENTWURF] {key}: {title}", "pre": " ".join(pre),
            "steps": [{"action": a, "expected": e} for a, e in steps], "platforms": item["platforms"], "release": item.get("release", "")}


# ----------------------------------------------------------------------------- CSV (Tosca/Jira import)
def _line(fields: list[str]) -> str:
    # whole record as one quoted cell, sub fields from the 4th on in double quotes - exactly like the Tosca export
    inner = f"{fields[0]};{fields[1]};{fields[2]};" + ";".join('""' + f + '""' for f in fields[3:])
    return '"' + inner + '"'


def to_tosca_csv(cases: list[dict], prefix: str) -> bytes:
    rows = ['"Issue Type;Summary;Test Case Identifier;Pre-Condition;Action;Expected Result"']
    for c in cases:
        summary = ascii_clean(c["title"])
        tc = f"{prefix}-{c['n']:03d}"
        pre = ascii_clean(sentence(c["pre"]))
        for s in c["steps"]:
            rows.append(_line(["Test", summary, tc, pre, ascii_clean(sentence(s["action"])), ascii_clean(sentence(s["expected"]))]))
    return ("\r\n".join(rows) + "\r\n").encode("ascii", "replace")


# ----------------------------------------------------------------------------- Word
def _p(text: str, bold: bool = False, size: int | None = None, style: str | None = None) -> str:
    rpr = ("<w:b/>" if bold else "") + (f'<w:sz w:val="{size}"/>' if size else "")
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f'<w:p>{ppr}<w:r>{"<w:rPr>" + rpr + "</w:rPr>" if rpr else ""}<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'


def _tc(text: str, width: int, header: bool = False) -> str:
    shade = '<w:shd w:val="clear" w:color="auto" w:fill="DAF1FC"/>' if header else ""
    return f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shade}</w:tcPr>{_p(text, bold=header)}</w:tc>'


def _table(rows: list[list[str]], widths: list[int]) -> str:
    borders = "".join(f'<w:{b} w:val="single" w:sz="4" w:space="0" w:color="9AA5B1"/>' for b in ("top", "left", "bottom", "right", "insideH", "insideV"))
    out = [f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/><w:tblBorders>{borders}</w:tblBorders></w:tblPr><w:tblGrid>'
           + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths) + "</w:tblGrid>"]
    for i, r in enumerate(rows):
        out.append("<w:tr>" + "".join(_tc(c, w, header=(i == 0)) for c, w in zip(r, widths)) + "</w:tr>")
    out.append("</w:tbl>")
    return "".join(out)


def _xml_safe(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s or "")


def to_docx(cases: list[dict], release_name: str) -> bytes:
    body = [_p(f"Testfallspezifikationen - {release_name} (Entwurf aus Release Notes)", bold=True, size=32, style="Title"),
            _p(f"Erstellt am {date.today().strftime('%d.%m.%Y')} aus den Release Notes. Alle Testfaelle sind Entwuerfe und muessen fachlich geprueft werden.")]
    for c in cases:
        body.append(_p(f"1.{c['n']} {_xml_safe(c['title'])}", bold=True, size=26, style="Heading2"))
        body.append(_p(f"Jira: {c['key']}"))
        body.append(_p("Vorbedingung:", bold=True))
        body.append(_p(_xml_safe(c["pre"])))
        body.append(_p("Testschritte", bold=True))
        rows = [["Schritt", "Aktion", "Erwartetes Ergebnis"]] + [[str(i), _xml_safe(s["action"]), _xml_safe(s["expected"])] for i, s in enumerate(c["steps"], 1)]
        body.append(_table(rows, [900, 4500, 4500]))
        body.append(_p(""))
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f'<w:body>{"".join(body)}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" w:header="708" w:footer="708" w:gutter="0"/></w:sectPr></w:body></w:document>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
              '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/><w:sz w:val="21"/></w:rPr></w:rPrDefault></w:docDefaults>'
              '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:pPr><w:spacing w:after="80"/></w:pPr></w:style>'
              '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="160"/></w:pPr><w:rPr><w:color w:val="AE130F"/></w:rPr></w:style>'
              '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="80"/></w:pPr><w:rPr><w:color w:val="2A363B"/></w:rPr></w:style>'
              '</w:styles>')
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    drels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/_rels/document.xml.rels", drels)
    return buf.getvalue()


def safe_name(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", ascii_clean(s)).strip("._") or "release"
    return s[:60]
