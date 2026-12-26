"""Parser for the "Release Notes" PDF export (Jira/Confluence layout, German).

Requires `pdfplumber` (pip install -r requirements.txt). Layout assumptions (stable across releases):
  * a title line  "[KBS Service-App] <Release name> - <dd.mm.yyyy> - ePA x.y.z-n - Produktversion a.b.c"
  * section headings  (Branding Task Tickets / ... Funktionalitaeten / Optimierungen /
    Geschlossene Fehlerbilder ... / Bekannte (offene) high und highest ... Fehlerbilder)
  * platform sub headings ("... IOS Defekts", "... Android Defects", "... Backend Defects")
  * ticket tables whose first column is the Jira key (may wrap as "EBH-" + number)
  * a line "<n> issues" closing every group, used as a self-check.
The parser is tolerant: unknown content is ignored, inconsistencies are reported as warnings.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path

try:  # optional dependency - a missing package is reported to the user, it must not crash the server
    import pdfplumber
except ImportError:  # pragma: no cover
    pdfplumber = None

MAX_PAGES = 400
KEY_RE = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")
SCOPES = ("ePA", "eRP FdV", "Sek IDP", "TI-Messenger")


def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _cell(c) -> str:
    return re.sub(r"\s+", " ", str(c or "").replace("\n", " ")).strip()


def _key(c) -> str | None:
    k = re.sub(r"\s+", "", str(c or ""))
    return k if KEY_RE.match(k) else None


def _scope(low: str) -> str:
    if "sek" in low:
        return "Sek IDP"
    if "ti-m" in low or "messenger" in low:
        return "TI-Messenger"
    if "erp" in low:
        return "eRP FdV"
    return "ePA"


def classify_line(text: str):
    """Return ('section', kind, scope) | ('platform', name) | ('count', n) | None."""
    t = text.strip()
    low = t.lower()
    if not t or len(t) > 100:
        return None
    if low.startswith("branding task"):
        return ("section", "branding", "ePA")
    if "funktionalit" in low and "optimier" in low:
        return ("section", "feature", _scope(low))
    if low.startswith("geschlossene fehlerbilder"):
        return ("section", "closed", _scope(low))
    if low.startswith("bekannte (offene)"):
        return ("section", "open", _scope(low))
    m = re.search(r"\b(ios|android|backend)\s+defe[ck]ts?\s*$", low)
    if m:
        return ("platform", m.group(1))
    m = re.match(r"^(\d+)\s+issues?$", low)
    if m:
        return ("count", int(m.group(1)))
    return None


def _page_events(page):
    tables = page.find_tables()
    boxes = [t.bbox for t in tables]
    events = [(t.bbox[1], 1, "table", t) for t in tables]
    try:
        lines = page.extract_text_lines(layout=False, strip=True, return_chars=False)
    except Exception:  # noqa: BLE001 - very old pdfplumber: fall back to plain text without positions
        lines = [{"text": s, "top": float(i), "bottom": float(i) + 1} for i, s in enumerate((page.extract_text() or "").splitlines())]
    for ln in lines:
        top, bottom = ln["top"], ln["bottom"]
        if any(b[1] - 2 <= top and bottom <= b[3] + 2 for b in boxes):
            continue
        events.append((top, 0, "line", ln["text"]))
    events.sort(key=lambda e: (e[0], e[1]))
    return events


def _columns(header: list[str], ncols: int) -> list[str]:
    """Names of the columns of a ticket table (key first)."""
    joined = " ".join(header).lower()
    if header:
        has_orig, has_status, has_fix = "orig" in joined, "status" in joined, "fix" in joined
    else:  # continuation table without header: infer from the number of columns
        has_orig, has_status, has_fix = ncols >= 4, ncols >= 5, ncols >= 6
    cols = ["key"] + (["orig"] if has_orig else []) + ["summary", "p"] + (["status"] if has_status else []) + (["fix"] if has_fix else [])
    if len(cols) != ncols:  # header and body disagree -> infer from the body
        cols = ["key"] + (["orig"] if ncols >= 4 else []) + ["summary", "p"] + (["status"] if ncols >= 5 else []) + (["fix"] if ncols >= 6 else [])
        cols = (cols + ["x"] * ncols)[:ncols]
    return cols


def _tags_platforms(summary: str) -> list[str]:
    s = summary.lower()
    out = []
    if re.search(r"\bios\b|iphone|liquid glass", s):
        out.append("ios")
    if "android" in s:
        out.append("android")
    return out


def _parse_pdf(path: Path) -> dict:
    if pdfplumber is None:
        raise RuntimeError("PDF support is missing - run: pip install pdfplumber")
    items: dict[tuple, dict] = {}
    checks: list[dict] = []
    warnings: list[str] = []
    modules: list[list[dict]] = []
    ref_reports: list[str] = []
    text_first = ""
    st = {"kind": None, "scope": None, "platform": None, "count": 0, "label": "", "base": ""}
    headings = 0

    with pdfplumber.open(path) as pdf:
        if len(pdf.pages) > MAX_PAGES:
            raise ValueError("PDF has too many pages")
        text_first = pdf.pages[0].extract_text() or ""
        all_text = []
        for page in pdf.pages:
            for _top, _o, typ, obj in _page_events(page):
                if typ == "line":
                    all_text.append(obj)
                    m = re.match(r"^(Execution Smoke.*\.docx)\s*$", obj.strip(), re.I)
                    if m:
                        ref_reports.append(m.group(1))
                    c = classify_line(obj)
                    if not c:
                        continue
                    if c[0] == "section":
                        headings += 1
                        st.update(kind=c[1], scope=c[2], platform=None, count=0, label=obj.strip(), base=obj.strip())
                    elif c[0] == "platform":
                        st.update(platform=c[1], count=0, label=f"{st['base']} / {obj.strip()}")
                    elif c[0] == "count" and st["kind"]:
                        ok = st["count"] == c[1]
                        checks.append({"group": st["label"], "declared": c[1], "parsed": st["count"], "ok": ok})
                        if not ok:
                            warnings.append(f"{st['label']}: {c[1]} issues declared, {st['count']} parsed")
                    continue
                rows = [[_cell(x) for x in r] for r in (obj.extract() or []) if r]
                if not rows:
                    continue
                if rows[0][0].lower().startswith("modul"):
                    modules.append([{"name": r[0], "version": r[1]} for r in rows[1:] if len(r) > 1 and r[0]])
                    continue
                if not st["kind"]:
                    continue
                header = rows[0] if rows[0][0].lower().startswith("key") else []
                body = rows[1:] if header else rows
                for r in body:
                    key = _key(r[0])
                    if not key:
                        continue
                    st["count"] += 1
                    if st["kind"] == "feature":
                        rec = {"summary": r[1] if len(r) > 1 else "", "notes": r[2] if len(r) > 2 else "", "orig": "", "status": "", "fix": ""}
                    else:
                        rec = {"notes": "", "orig": "", "status": "", "fix": "", "summary": ""}
                        for name, val in zip(_columns(header, len(r)), r):
                            if name in ("orig", "summary", "status", "fix"):
                                rec[name] = re.sub(r"(?<=[A-Za-z])-\s+(?=\d)", "-", val) if name == "orig" else val
                    plat = [st["platform"]] if st["platform"] else (_tags_platforms(rec["summary"]) or ["ios", "android"])
                    ident = (st["kind"], st["scope"], key)
                    it = items.get(ident)
                    if it is None:
                        items[ident] = {"key": key, "kind": st["kind"], "scope": st["scope"], "platforms": list(plat),
                                        "summary": rec["summary"], "notes": rec["notes"], "origId": rec["orig"],
                                        "status": rec["status"].upper(), "fixVersion": rec["fix"]}
                    else:
                        it["platforms"] = sorted(set(it["platforms"]) | set(plat))
                        for f in ("summary", "notes", "origId", "status", "fixVersion"):
                            src = {"origId": "orig", "fixVersion": "fix"}.get(f, f)
                            if not it[f] and rec[src]:
                                it[f] = rec[src].upper() if f == "status" else rec[src]
    if not headings:
        raise ValueError("Not a recognised release-notes layout (no ticket sections found)")
    return {"items": list(items.values()), "checks": checks, "warnings": warnings, "modules": modules,
            "refReports": list(dict.fromkeys(ref_reports)), "first": text_first, "text": "\n".join(all_text)}


def _meta(first: str, text: str, filename: str) -> dict:
    lines = [ln.strip() for ln in first.splitlines() if ln.strip()]
    head = []
    for ln in lines:
        if ln.lower().startswith("export pdf"):
            break
        head.append(ln)
    title = " ".join(head) or Path(filename).stem
    m = re.search(r"\]\s*(?P<name>.+?)\s*[-\u2013]\s*(?P<d>\d{1,2}\.\d{1,2}\.\d{4})", title)
    name = (m.group("name") if m else re.sub(r"^\[[^\]]*\]\s*", "", title).split(" - ")[0]).strip()
    date = None
    if m:
        try:
            date = datetime.strptime(m.group("d"), "%d.%m.%Y").strftime("%Y-%m-%d")
        except ValueError:
            date = None
    fm = re.search(r"FixVersion[^\"\u201c]*[\"\u201c]([^\"\u201d]+)[\"\u201d]", text) or re.search(r"FixVersion[^\"\u201c]*[\"\u201c]([^\"\u201d]+)[\"\u201d]", first)
    fix = fm.group(1).strip() if fm else ""
    fix_core = re.sub(r"[_\s]*\d{1,2}\.\d{1,2}\.\d{4}$", "", fix)
    keys = [k for k in (squash(fix_core), squash(name)) if k]
    epa = re.search(r"ePA\s+(\d+(?:\.\d+)+(?:-\d+)?)", title)
    prod = re.search(r"Produktversion\s+(\d+(?:\.\d+)+)", title)
    builds = [ln for ln in lines if ln.startswith("KBS ")][:8]
    return {"title": title, "name": name or Path(filename).stem, "date": date, "fixVersion": fix, "releaseKeys": keys,
            "epaVersion": epa.group(1) if epa else "", "productVersion": prod.group(1) if prod else "", "builds": builds}


def parse_release_notes(path: Path) -> dict:
    parsed = _parse_pdf(path)
    meta = _meta(parsed["first"], parsed["text"], path.name)
    st = path.stat()
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone().strftime("%Y-%m-%dT%H:%M:%S")
    mods = parsed["modules"]
    return {
        "id": hashlib.sha1(path.name.encode("utf-8")).hexdigest()[:10],
        "file": path.name,
        **meta,
        "ts": meta["date"] or mtime[:10],
        "modules": {"ios": mods[0] if mods else [], "android": mods[1] if len(mods) > 1 else []},
        "items": parsed["items"],
        "checks": parsed["checks"],
        "warnings": parsed["warnings"],
        "refReports": parsed["refReports"],
        "modified": mtime,
        "size": st.st_size,
    }


if __name__ == "__main__":  # python release_parser.py file.pdf
    import json
    import sys
    r = parse_release_notes(Path(sys.argv[1]))
    r["items"] = f"{len(r['items'])} items"
    print(json.dumps(r, indent=2, ensure_ascii=False))
