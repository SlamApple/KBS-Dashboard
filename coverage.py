"""Release coverage: how well do existing test cases cover what a release changed, and what should be regression tested?

Deterministic and explainable - no AI involved:
  1. every release-note item is reduced to *topic concepts* (e.g. representative, consent, search, export ...)
     using a German/English concept dictionary (extendable via the optional "concepts" key in areas.json),
  2. every test case (smoke test run or library case) is reduced to concepts the same way,
  3. an item is matched to a test when the test covers a large share of the item's (idf weighted) concepts;
     a Jira key link between item and test is always a strong match,
  4. matches are turned into a coverage status per item, per area, and a regression recommendation.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict

import analytics

# --------------------------------------------------------------------------- concept dictionary
# id -> (label, [substrings]); substring "=x" means whole word x. Matching runs on normalised text
# (lower case, umlauts -> ae/oe/ue, punctuation -> space).
CONCEPTS: dict[str, tuple[str, list[str]]] = {
    "representative": ("Representative", ["vertreter", "vertretung", "representative", "bevollmaechtig", "stellvertret"]),
    "search": ("Search", ["suche", "search", "volltext", "full text", "fulltext"]),
    "filter": ("Filter", ["filter", "anwenden"]),
    "consent": ("Consent", ["einwilligung", "consent", "widerruf", "widerspruch", "revocation", "revoke", "opt out", "zustimm", "=dse", "terms and conditions", "ccm"]),
    "legal": ("Legal texts", ["impressum", "=agb", "datenschutz", "rechtliche", "legal", "privacy"]),
    "push": ("Push", ["push", "benachrichtig", "notification"]),
    "document": ("Documents", ["dokument", "document", "hochlad", "upload", "datei", "=pdf", "=file", "foto", "photo", "image", "bild"]),
    "export": ("Export / download", ["export", "download", "herunterlad", "teilen", "share"]),
    "medication": ("Medication", ["medikation", "medikament", "medication", "rezept", "prescription"]),
    "protocol": ("Action protocol", ["protokoll", "protocol", "audit"]),
    "login": ("Login / registration", ["registrier", "registration", "login", "anmeld", "gesundheitsid", "geraete", "single sign", "=sso", "abgemeldet", "device"]),
    "onboarding": ("Onboarding", ["onboarding", "begruessung", "welcome"]),
    "offline": ("Offline mode", ["offline"]),
    "lei": ("Entitlements (LEI)", ["=lei", "entitlement", "berechtigung", "zugriff auf kategorie", "krankenhaus"]),
    "diga": ("DiGA", ["diga"]),
    "vaccination": ("Vaccination", ["impf", "vaccin"]),
    "child": ("Child / mother record", ["kinder", "child", "mutterakte", "muetter", "mother", "dental", "zahn", "parental", "=mio", "=mios"]),
    "donation": ("Data donation", ["datenspende", "data donation", "sekundaerdaten"]),
    "billing": ("Billing", ["abrechnung", "billing", "rechnung"]),
    "settings": ("Profile & settings", ["profil", "profile", "einstellung", "settings", "e mail", "email"]),
    "ui_visual": ("UI / visual", ["farbe", "color", "colour", "symbol", "icon", "kontrast", "layout", "textfarbe", "schriftfarbe", "kopfzeile",
                                   "schaltflaeche", "button", "linie", "gepunktet", "abstand", "ausrichtung", "darstellung", "liquid glass", "querformat",
                                   "abgeschnitten", "hintergrund", "untertitel", "ueberschrift"]),
    "accessibility": ("Accessibility", ["barrierefrei", "voiceover", "accessib", "talkback"]),
    "crash": ("Crash / stability", ["absturz", "stuerzt", "abgestuerzt", "crash", "transactnative"]),
    "inactivity": ("Inactivity / session", ["inaktiv", "inactiv", "sitzung", "session", "zuletzt besuchte"]),
    "messenger": ("TI-Messenger", ["messenger", "=ti m", "timepa", "raumerstellung"]),
    "parity": ("iOS / Android parity", ["unterschied", "deviation", "differ", "uneinheitlich", "difference"]),
    "platform": ("Platform / build", ["=sdk", "compilesdk", "targetsdk", "bibliothek", "build version", "strings update", "string update", "versionen erhoehen"]),
    "treatment": ("Treatment case", ["behandlungsfall"]),
    "links": ("Links / navigation", ["klickbar", "=link", "=links", "hyperlink", "=url", "=urls", "hilfebereich", "seitenmenue", "burgermenue", "ruecksprung", "navigation"]),
    "security": ("Security", ["dos angriff", "=bsi", "=cve", "sicherheitsvorfall", "sicherheit", "zulassung", "passwort", "verschluessel"]),
    "backend": ("Backend / IDP", ["backend", "=idp", "nevis", "=hsm", "fido", "federation", "opentelemetry", "proxy"]),
}

# concept -> functional area. Names equal to areas.json areas link the release items to the smoke results of that area.
# Order = priority when an item touches several concepts (functional domains first, cross-cutting concerns last).
CONCEPT_AREA = [
    ("representative", "Representatives"), ("lei", "Entitlements (LEI)"), ("consent", "Billing & Privacy"), ("billing", "Billing & Privacy"),
    ("push", "Push Notifications"), ("medication", "Medication & e-Prescription"), ("diga", "DiGA"), ("vaccination", "Child & Vaccination Records"),
    ("child", "Child & Vaccination Records"), ("donation", "Data Donation"), ("search", "Search"), ("filter", "Search"),
    ("document", "Documents"), ("export", "Documents"), ("protocol", "Profile & Settings"), ("settings", "Profile & Settings"),
    ("login", "Login, Registration & SSO"), ("onboarding", "Login, Registration & SSO"), ("treatment", "Treatment Cases"),
    ("messenger", "TI-Messenger"), ("backend", "Backend / IDP"), ("legal", "Legal Texts & Links"), ("links", "Links & Navigation"), ("security", "Security & Approval"),
    ("offline", "Stability, Offline & Session"), ("inactivity", "Stability, Offline & Session"), ("crash", "Stability, Offline & Session"),
    ("accessibility", "UI & Accessibility"), ("parity", "UI & Accessibility"), ("ui_visual", "UI & Accessibility"),
]
WEIGHT = {"feature": 3, "open": 2, "closed": 1, "branding": 0}
CREDIT = {"verified": 1.0, "failing": 0.6, "specified": 0.75, "drafted": 0.5, "partial": 0.4, "gap": 0.0}
STRONG, WEAK = 0.6, 0.25
GENERIC = frozenset({"ui_visual", "parity", "links", "accessibility"})   # wording shared by many unrelated tests
LEVELS = (("critical", 100), ("high", 60), ("medium", 25), ("low", 1))


def norm(s: str) -> str:
    s = (s or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " " + re.sub(r"[^a-z0-9]+", " ", s).strip() + " "


def build_concepts(extra: dict | None) -> list[tuple[str, str, list[str]]]:
    table = {k: (v[0], list(v[1])) for k, v in CONCEPTS.items()}
    for cid, spec in (extra or {}).items():
        try:
            label = str(spec.get("label", cid))
            subs = [str(x) for x in spec.get("keywords", [])]
        except AttributeError:
            continue
        if re.fullmatch(r"[a-z0-9_]{1,30}", str(cid)) and subs:
            table[str(cid)] = (label[:60], subs[:60])
    out = []
    for cid, (label, subs) in table.items():
        prepared = []
        for s in subs:
            word = s.startswith("=")
            n = norm(s[1:] if word else s)
            prepared.append(n if word else n.strip())
            if word:
                prepared[-1] = "=" + n.strip()
        out.append((cid, label, prepared))
    return out


def concepts_of(text: str, table) -> frozenset:
    t = norm(text)
    found = set()
    for cid, _label, subs in table:
        for s in subs:
            if s.startswith("="):
                if f" {s[1:]} " in t:
                    found.add(cid)
                    break
            elif s in t:
                found.add(cid)
                break
    return frozenset(found)


def _area_of(concepts: frozenset, areas: list[dict], it: dict) -> str:
    for cid, area in CONCEPT_AREA:
        if cid in concepts:
            return area
    name = analytics.classify(areas, it["summary"], it["notes"])
    return "Unclassified" if name == analytics.FALLBACK_AREA else name


def _level(score: float) -> str:
    for name, minimum in LEVELS:
        if score >= minimum:
            return name
    return "ok"


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _pct(n: float, d: float) -> float | None:
    return round(100.0 * n / d, 1) if d else None


# --------------------------------------------------------------------------- corpus
def smoke_cases(reports: list[dict], rel_keys: list[str]) -> tuple[list[dict], dict]:
    """One case per smoke test, with per-platform result of the executions belonging to the release."""
    matched = [r for r in reports if _squash(r["release"]) in rel_keys or any(k and k in _squash(r["release"]) for k in rel_keys)]
    basis = matched or reports
    latest: dict[str, dict] = {}
    for r in sorted(basis, key=lambda r: (r["ts"] or "", r["modified"])):
        latest[r["platform"]] = r
    cases: dict[str, dict] = {}
    for plat, rep in latest.items():
        for run in rep["runs"]:
            c = cases.setdefault(run["key"], {"src": "smoke", "id": run["key"], "key": run["key"], "title": run["summary"], "status": {},
                                              "reqKeys": [], "primary": "", "secondary": "", "file": rep["file"], "draft": False})
            c["status"][plat] = run["status"]
            if not c["primary"]:
                reqs = " ".join(q["summary"] for q in run["requirements"])
                c["primary"] = f"{run['summary']} {reqs}"
                c["secondary"] = " ".join(f"{s.get('action', '')} {s.get('expected', '')}" for s in run["steps"])
                c["reqKeys"] = sorted({q["key"] for q in run["requirements"] if q.get("key")})
    info = {"matched": bool(matched), "executions": [{"file": r["file"], "platform": p, "release": r["release"]} for p, r in sorted(latest.items())],
            "platforms": sorted(latest)}
    return list(cases.values()), info


def library_cases(library: list[dict]) -> list[dict]:
    return [{"src": "library", "id": c["id"], "key": "", "title": c["title"], "status": {}, "reqKeys": c.get("reqKeys", []),
             "primary": f"{c['title']} {c.get('scope', '')}", "secondary": c["text"],
             "file": c["file"], "ref": c.get("ref", ""), "draft": c.get("draft", False), "steps": len(c["steps"])} for c in library]


# --------------------------------------------------------------------------- coverage of one release
def release_coverage(release: dict, reports: list[dict], library: list[dict], state: dict, areas: list[dict], extra_concepts: dict | None) -> dict:
    table = build_concepts(extra_concepts)
    labels = {cid: label for cid, label, _ in table}
    smoke, basis = smoke_cases(reports, release.get("releaseKeys", []))
    lib = library_cases(library)
    docs = smoke + lib
    for d in docs:
        d["concepts"] = concepts_of(d["primary"], table)                       # what the test is about (title, requirements)
        d["deep"] = concepts_of(d["secondary"], table) - d["concepts"]         # only mentioned inside the steps
    df: dict[str, int] = defaultdict(int)
    for d in docs:
        for c in d["concepts"] | d["deep"]:
            df[c] += 1
    n_docs = max(1, len(docs))
    idf = lambda c: math.log(1 + n_docs / (df.get(c, 0) + 0.5))  # noqa: E731
    state_tests = {t["key"]: t for t in state.get("tests", [])}
    plat_avail = set(basis["platforms"])

    items_out = []
    for it in release["items"]:
        text = f"{it['summary']} {it['notes']}"
        concepts = concepts_of(text, table)
        uid = f"{it['kind']}:{it['scope']}:{it['key']}"
        technical = it["kind"] == "branding" or "platform" in concepts
        outside = it["scope"] != "ePA" and not technical
        rec = {
            "uid": uid, "key": it["key"], "kind": it["kind"], "scope": it["scope"], "platforms": it["platforms"], "summary": it["summary"],
            "notes": it["notes"], "origId": it["origId"], "openStatus": it["status"], "fixVersion": it["fixVersion"],
            "concepts": sorted(labels.get(c, c) for c in concepts), "conceptIds": sorted(concepts), "weight": WEIGHT.get(it["kind"], 1), "matches": [],
        }
        if technical:
            rec.update(status="technical", area="Platform / Build", score=0.0)
            items_out.append(rec)
            continue
        rec["area"] = it["scope"] if outside else _area_of(concepts, areas, it)
        if outside:
            rec.update(status="outside", score=0.0)
            items_out.append(rec)
            continue
        total = sum(idf(c) for c in concepts)
        direct_keys = {it["key"]} | ({k for k in re.findall(r"[A-Z][A-Z0-9]+-\d+", re.sub(r"(?<=-)\s+(?=\d)", "", it["origId"] or ""))})
        cands = []
        for d in docs:
            direct = bool(direct_keys & set(d["reqKeys"]))
            shared = concepts & d["concepts"]
            deep = concepts & d["deep"]
            if d["draft"] and not direct:      # a generated draft only ever covers the ticket it was generated for
                continue
            if not shared and not deep and not direct:
                continue
            score = 0.0
            if total and shared:
                recall = sum(idf(c) for c in shared) / total
                doc_w = sum(idf(c) for c in d["concepts"]) or 1.0
                precision = sum(idf(c) for c in shared) / doc_w
                score = recall * (0.55 + 0.45 * precision)
            if total and deep:   # topic only appears inside the test steps -> never better than "partial"
                score = max(score, min(0.45, 0.45 * sum(idf(c) for c in deep | shared) / total))
            if not (shared - GENERIC) and not deep:   # only generic wording in common -> at most a weak match
                score = min(score, 0.45)
            if direct:
                score = 1.0
            if score < WEAK:
                continue
            shared = shared | deep
            cands.append({"src": d["src"], "id": d["id"], "key": d["key"], "title": d["title"], "file": d["file"], "ref": d.get("ref", ""),
                          "score": round(score, 2), "strong": score >= STRONG, "direct": direct, "draft": d["draft"], "status": d["status"],
                          "shared": sorted(labels.get(c, c) for c in shared)})
        cands.sort(key=lambda m: (-m["score"], m["src"] != "smoke", m["title"]))
        rel_plats = [p for p in ("ios", "android") if p in it["platforms"] and p in plat_avail] or sorted(plat_avail)
        strong_smoke = [m for m in cands if m["strong"] and m["src"] == "smoke"]
        strong_lib = [m for m in cands if m["strong"] and m["src"] == "library"]
        weak = [m for m in cands if not m["strong"]]
        if strong_smoke:
            res = [m["status"].get(p) for m in strong_smoke for p in rel_plats if m["status"].get(p)]
            if res and all(s == "PASS" for s in res):
                status = "verified"
            elif res:
                status = "failing"
            else:
                status = "specified"
        elif strong_lib:
            status = "specified" if any(not m["draft"] for m in strong_lib) else "drafted"
        elif weak:
            status = "partial"
        else:
            status = "gap"
        if not concepts and status == "gap":
            rec["noTopic"] = True
        rec["matches"] = cands[:4]
        rec["matchCount"] = len(cands)
        rec["status"] = status
        rec["score"] = cands[0]["score"] if cands else 0.0
        items_out.append(rec)

    # ---- per area ---------------------------------------------------------------------------
    by_area: dict[str, list[dict]] = defaultdict(list)
    for r in items_out:
        if r["status"] not in ("technical", "outside"):
            by_area[r["area"]].append(r)
    smoke_by_area: dict[str, list[dict]] = defaultdict(list)
    for c in smoke:
        smoke_by_area[state_tests.get(c["key"], {}).get("area") or analytics.classify(areas, c["title"], "")].append(c)
    areas_out = []
    for name, rows in by_area.items():
        counts = {k: sum(1 for r in rows if r["status"] == k) for k in CREDIT}
        n = len(rows)
        gap_points = sum(r["weight"] * (1 - CREDIT[r["status"]]) for r in rows)
        open_def = [r for r in rows if r["kind"] == "open"]
        sm = smoke_by_area.get(name, [])
        smoke_keys = sorted(c["key"] for c in sm)
        fail_keys = sorted(c["key"] for c in sm if any(v != "PASS" for v in c["status"].values()))
        score = round(10 * gap_points + 4 * len(open_def) + 12 * len(fail_keys), 1)
        gaps = [r for r in rows if r["status"] in ("gap", "partial")]
        actions = []
        if fail_keys:
            actions.append(f"Re-run {len(fail_keys)} failing smoke test(s): " + ", ".join(fail_keys[:6]))
        if rows and smoke_keys:
            plats = sorted({p for r in rows for p in r["platforms"] if p in ("ios", "android")})
            actions.append(f"Regression-test the {len(smoke_keys)} smoke test(s) of this area" + (f" on {' + '.join(p.upper() if p == 'ios' else p.capitalize() for p in plats)}" if plats else ""))
        elif rows:
            actions.append("No smoke test exists for this area - verify manually")
        if gaps:
            actions.append(f"Create / extend test cases for {len(gaps)} change(s) without full coverage")
        if open_def:
            actions.append(f"Re-check {len(open_def)} known open defect(s) ({', '.join(r['key'] for r in open_def[:4])}{' …' if len(open_def) > 4 else ''})")
        feats = sum(1 for r in rows if r["kind"] == "feature")
        areas_out.append({
            "name": name, "items": n, "features": feats, "closed": sum(1 for r in rows if r["kind"] == "closed"), "open": len(open_def),
            "counts": counts, "coverage": _pct(sum(CREDIT[r["status"]] for r in rows), n), "verifiedPct": _pct(counts["verified"], n),
            "score": score, "level": _level(score), "smokeTests": smoke_keys, "smokeFailing": fail_keys,
            "gapItems": [r["uid"] for r in gaps], "itemUids": [r["uid"] for r in rows], "actions": actions,
            "platforms": sorted({p for r in rows for p in r["platforms"] if p in ("ios", "android")}),
        })
    areas_out.sort(key=lambda a: (-a["score"], a["name"]))

    applicable = [r for r in items_out if r["status"] not in ("technical", "outside")]
    cnt = {k: sum(1 for r in applicable if r["status"] == k) for k in CREDIT}
    technical = [r for r in items_out if r["status"] == "technical"]
    outside = [r for r in items_out if r["status"] == "outside"]
    plat_run = sorted({p for r in technical for p in r["platforms"] if p in ("ios", "android")})
    global_actions = []
    for p in plat_run:
        keys = [r["key"] for r in technical if p in r["platforms"]]
        global_actions.append({"platform": p, "items": keys,
                               "text": f"Platform / build change on {'iOS' if p == 'ios' else 'Android'} ({', '.join(keys[:4])}) - run the complete smoke suite on this platform"})
    changed = {a["name"] for a in areas_out}
    other_fail = sorted(c["key"] for area, cs in smoke_by_area.items() if area not in changed for c in cs if any(v != "PASS" for v in c["status"].values()))
    if other_fail:
        global_actions.append({"platform": "", "items": other_fail, "text": f"Failing smoke test(s) in areas without release changes: {', '.join(other_fail[:6])}"})
    kpis = {
        "items": len(items_out), "applicable": len(applicable), **{k: v for k, v in cnt.items()},
        "technical": len(technical), "outside": len(outside),
        "coverage": _pct(sum(CREDIT[r["status"]] for r in applicable), len(applicable)),
        "verifiedPct": _pct(cnt["verified"], len(applicable)),
        "openDefects": sum(1 for r in applicable if r["kind"] == "open"),
        "areasToTest": sum(1 for a in areas_out if a["level"] in ("critical", "high", "medium")),
    }
    return {
        "release": {k: release[k] for k in ("id", "name", "date", "file", "title", "fixVersion", "epaVersion", "productVersion", "builds",
                                           "modules", "refReports", "warnings")},
        "checks": {"ok": all(c["ok"] for c in release["checks"]), "total": len(release["checks"]), "failed": [c for c in release["checks"] if not c["ok"]]},
        "basis": {**basis, "smokeTests": len(smoke), "libraryCases": len(lib), "libraryFiles": len({c["file"] for c in lib})},
        "kpis": kpis, "items": items_out, "areas": areas_out, "globalActions": global_actions,
        "outside": [{"scope": s, "count": sum(1 for r in outside if r["scope"] == s), "open": sum(1 for r in outside if r["scope"] == s and r["kind"] == "open")}
                    for s in sorted({r["scope"] for r in outside})],
        "conceptLabels": labels,
    }


def release_overview(cov: dict) -> dict:
    r, k = cov["release"], cov["kpis"]
    return {"id": r["id"], "name": r["name"], "date": r["date"], "file": r["file"], "epaVersion": r["epaVersion"], "items": k["items"],
            "applicable": k["applicable"], "coverage": k["coverage"], "verifiedPct": k["verifiedPct"], "gap": k["gap"], "partial": k["partial"],
            "areasToTest": k["areasToTest"], "openDefects": k["openDefects"], "smokeMatched": cov["basis"]["matched"],
            "top": [a["name"] for a in cov["areas"][:3] if a["level"] in ("critical", "high")]}


def load_extra_concepts(config_path) -> dict:
    """Optional "concepts" section of areas.json: {"id": {"label": "...", "keywords": ["..."]}} - extends / overrides the dictionary."""
    import json
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        extra = data.get("concepts", {})
        return extra if isinstance(extra, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}
