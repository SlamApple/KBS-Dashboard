"""Analytics on top of parsed smoke test reports: areas, trends and retest priorities."""
from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_AREAS = {
    "_comment": "Edit freely - changes are picked up automatically. First matching area wins; "
                "keywords are matched (case-insensitive) against the test title, then against linked requirements.",
    "areas": [
        {"name": "Push Notifications", "keywords": ["push notification"]},
        {"name": "Search", "keywords": ["full-text search", "fulltext", "search"]},
        {"name": "Data Donation", "keywords": ["data donation"]},
        {"name": "DiGA", "keywords": ["diga"]},
        {"name": "Child & Vaccination Records", "keywords": ["child record", "dental", "mios", "vaccination", "parental"]},
        {"name": "Entitlements (LEI)", "keywords": ["entitlement", " lei "]},
        {"name": "Representatives", "keywords": ["representative"]},
        {"name": "Billing & Privacy", "keywords": ["billing", "consent", "opt out"]},
        {"name": "Medication & e-Prescription", "keywords": ["eprescription", "medication"]},
        {"name": "Login, Registration & SSO", "keywords": ["registration", "login", "single-sign-on", "sso"]},
        {"name": "Profile & Settings", "keywords": ["e-mail", "profile menu", "protocol", "settings"]},
        {"name": "Documents", "keywords": ["document", "photo", "pdf", "image"]},
    ],
}
FALLBACK_AREA = "Other"
LEVELS = (("critical", 50), ("high", 30), ("medium", 15), ("low", 1))


def load_areas(config_path: Path) -> list[dict]:
    try:
        if not config_path.exists():
            config_path.write_text(json.dumps(DEFAULT_AREAS, indent=2, ensure_ascii=False), encoding="utf-8")
        data = json.loads(config_path.read_text(encoding="utf-8"))
        areas = [
            {"name": str(a["name"]), "keywords": [str(k).lower() for k in a.get("keywords", [])]}
            for a in data.get("areas", []) if a.get("name")
        ]
        if areas:
            return areas
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return [{"name": a["name"], "keywords": a["keywords"]} for a in DEFAULT_AREAS["areas"]]


def classify(areas: list[dict], title: str, req_text: str) -> str:
    for text in (f" {title.lower()} ", f" {req_text.lower()} "):
        for a in areas:
            if any(k in text for k in a["keywords"]):
                return a["name"]
    return FALLBACK_AREA


def _level(score: int) -> str:
    for name, minimum in LEVELS:
        if score >= minimum:
            return name
    return "ok"


def _rate(n: int, d: int) -> float | None:
    return round(100.0 * n / d, 1) if d else None


def _run_summary(run: dict, area: str) -> dict:
    return {
        "key": run["key"], "rank": run["rank"], "summary": run["summary"], "area": area,
        "status": run["status"], "assignee": run["assignee"], "executedBy": run["executedBy"],
        "startedOn": run["startedOn"], "finishedOn": run["finishedOn"], "defects": run["defectKeys"],
        "stepCounts": run["stepCounts"], "steps": len(run["steps"]), "reqCount": run["reqCount"],
        "testSets": len(run["testSets"]), "hasComment": bool(run["comment"]),
    }


def build_state(reports: list[dict], areas: list[dict]) -> dict:
    reports = sorted(reports, key=lambda r: (r["ts"] or "", r["modified"], r["file"]))

    # latest execution per platform = "current" state
    current_by_platform: dict[str, str] = {}
    for r in reports:
        current_by_platform[r["platform"]] = r["id"]
    current_ids = set(current_by_platform.values())

    tests: dict[str, dict] = {}
    area_of: dict[str, str] = {}
    executions: list[dict] = []

    for idx, rep in enumerate(reports):
        runs_out = []
        step_tot = {"PASS": 0, "FAIL": 0, "TODO": 0, "EXECUTING": 0, "ABORTED": 0, "OTHER": 0}
        for run in rep["runs"]:
            req_text = " ".join(q["summary"] for q in run["requirements"])
            area = area_of.get(run["key"]) or classify(areas, run["summary"], req_text)
            area_of[run["key"]] = area
            runs_out.append(_run_summary(run, area))
            for k, v in run["stepCounts"].items():
                step_tot[k] += v
            t = tests.setdefault(run["key"], {"key": run["key"], "history": []})
            t["summary"] = run["summary"]
            t["area"] = area
            t["reqCount"] = run["reqCount"]
            t["history"].append({
                "execId": rep["id"], "platform": rep["platform"], "ts": rep["ts"], "order": idx,
                "status": run["status"], "assignee": run["assignee"], "executedBy": run["executedBy"],
                "startedOn": run["startedOn"], "defects": run["defectKeys"], "stepCounts": run["stepCounts"],
                "steps": len(run["steps"]), "comment": bool(run["comment"]),
            })
        c = rep["counts"]
        total = c["total"]
        executions.append({
            **{k: rep[k] for k in ("id", "file", "platform", "release", "build", "executionKey", "testPlan",
                                   "project", "started", "finished", "ts", "modified", "size")},
            "counts": c, "passRate": _rate(c["PASS"], total),
            "executedRate": _rate(total - c["TODO"] - c["EXECUTING"], total),
            "stepCounts": step_tot, "stepPassRate": _rate(step_tot["PASS"], sum(step_tot.values())),
            "current": rep["id"] in current_ids,
            "runs": runs_out,
        })

    # ---- changes versus previous execution on same platform ---------------------------
    last_by_platform: dict[str, dict] = {}
    for e in executions:
        prev = last_by_platform.get(e["platform"])
        cur_status = {r["key"]: r["status"] for r in e["runs"]}
        if prev:
            prev_status = {r["key"]: r["status"] for r in prev["runs"]}
            e["changes"] = {
                "previous": prev["id"],
                "newFails": sorted(k for k, s in cur_status.items() if s != "PASS" and prev_status.get(k) == "PASS"),
                "fixed": sorted(k for k, s in cur_status.items() if s == "PASS" and prev_status.get(k) not in (None, "PASS")),
                "stillFailing": sorted(k for k, s in cur_status.items() if s != "PASS" and prev_status.get(k) not in (None, "PASS")),
                "newTests": sorted(k for k in cur_status if k not in prev_status),
                "removedTests": sorted(k for k in prev_status if k not in cur_status),
            }
        else:
            e["changes"] = None
        last_by_platform[e["platform"]] = e

    # ---- retest scoring ----------------------------------------------------------
    platforms = sorted(current_by_platform)
    for t in tests.values():
        reasons: list[dict] = []
        cur_entries: dict[str, dict | None] = {}

        def add(points: int, text: str, platform: str | None = None):
            reasons.append({"points": points, "text": text, "platform": platform})

        for plat in platforms:
            exec_id = current_by_platform[plat]
            entry = next((h for h in t["history"] if h["execId"] == exec_id), None)
            cur_entries[plat] = entry
            if entry is None:
                add(25, "Not part of the latest execution - coverage gap", plat)
                continue
            earlier = [h for h in t["history"] if h["platform"] == plat and h["order"] < entry["order"]]
            st, sc = entry["status"], entry["stepCounts"]
            if st == "FAIL":
                add(50, "Failed in latest execution", plat)
                if earlier and earlier[-1]["status"] == "PASS":
                    add(20, "Regression - passed in the previous execution", plat)
                fails_before = sum(1 for h in earlier if h["status"] == "FAIL")
                if fails_before:
                    add(15, f"Recurring failure ({fails_before + 1} executions)", plat)
                if entry["steps"] and sc["FAIL"] == 0:
                    add(10, "Marked FAIL but no failed step recorded - result needs verification", plat)
                if sc["TODO"] and sc["FAIL"] and entry["steps"]:
                    add(10, f"{sc['TODO']} of {entry['steps']} step(s) not executed after the failure", plat)
            elif st in ("TODO", "EXECUTING", "ABORTED"):
                add(40, f"Not completed ({st.lower()})", plat)
            elif st == "OTHER":
                add(20, "Unknown status", plat)
            else:  # PASS - look for hidden problems
                if sc["FAIL"]:
                    add(25, f"Marked PASS but {sc['FAIL']} step(s) failed", plat)
                elif sc["TODO"] and entry["steps"]:
                    add(15, f"Marked PASS but {sc['TODO']} of {entry['steps']} step(s) not executed", plat)
        cur_defects = sorted({d for e in cur_entries.values() if e for d in e["defects"]})
        if cur_defects:
            add(min(20, 10 * len(cur_defects)), "Linked defect(s): " + ", ".join(cur_defects))

        statuses = {p: (e["status"] if e else None) for p, e in cur_entries.items()}
        if len({s for s in statuses.values() if s}) > 1:
            add(10, "Platforms disagree: " + ", ".join(f"{p} {s}" for p, s in statuses.items() if s))
        for plat in platforms:  # flakiness
            seq = [h["status"] for h in t["history"] if h["platform"] == plat]
            flips = sum(1 for a, b in zip(seq, seq[1:]) if a != b)
            if flips >= 2:
                add(10, f"Unstable result history ({flips} status changes)", plat)
        if reasons and t["reqCount"] >= 3:
            add(min(10, t["reqCount"]), f"Impact: covers {t['reqCount']} requirement(s)")

        t["reasons"] = reasons
        t["score"] = sum(r["points"] for r in reasons)
        t["level"] = _level(t["score"])
        t["current"] = {p: (e["status"] if e else None) for p, e in cur_entries.items()}
        t["needsRetest"] = t["score"] >= 15
        t["defects"] = sorted({d for h in t["history"] for d in h["defects"]})
        t["platforms"] = sorted({h["platform"] for h in t["history"]})
        t["runsCount"] = len(t["history"])
        t["history"].sort(key=lambda h: (h["ts"] or "", h["order"]))
        for h in t["history"]:
            h.pop("order", None)

    # ---- areas ------------------------------------------------------------------------------
    area_names = [a["name"] for a in areas] + [FALLBACK_AREA]
    areas_out = []
    for name in area_names:
        keys = sorted(k for k, t in tests.items() if t["area"] == name)
        if not keys:
            continue
        cur = {}
        for plat in platforms:
            sts = [tests[k]["current"].get(plat) for k in keys]
            tot = sum(1 for s in sts if s)
            cur[plat] = {"total": tot, "pass": sts.count("PASS"), "fail": sts.count("FAIL"),
                         "other": tot - sts.count("PASS") - sts.count("FAIL"), "passRate": _rate(sts.count("PASS"), tot)}
        trend = []
        for e in executions:
            rs = [r for r in e["runs"] if r["area"] == name]
            if rs:
                npass = sum(1 for r in rs if r["status"] == "PASS")
                trend.append({"execId": e["id"], "platform": e["platform"], "ts": e["ts"], "total": len(rs),
                              "pass": npass, "passRate": _rate(npass, len(rs))})
        retest = [k for k in keys if tests[k]["needsRetest"]]
        areas_out.append({
            "name": name, "tests": keys, "current": cur, "trend": trend,
            "retest": sorted(retest, key=lambda k: -tests[k]["score"]),
            "risk": sum(tests[k]["score"] for k in keys),
            "maxScore": max((tests[k]["score"] for k in keys), default=0),
        })
    areas_out.sort(key=lambda a: (-a["risk"], a["name"]))

    retest_all = sorted((t for t in tests.values() if t["needsRetest"]), key=lambda t: (-t["score"], t["key"]))
    summary = {
        "platforms": platforms,
        "currentExecutions": current_by_platform,
        "testCount": len(tests),
        "retestCount": len(retest_all),
        "criticalCount": sum(1 for t in retest_all if t["level"] == "critical"),
        "openDefects": sorted({d for t in tests.values() for d in t["defects"]}),
        "history": len(executions),
    }
    trend = [{"execId": e["id"], "platform": e["platform"], "ts": e["ts"], "release": e["release"], "build": e["build"],
              "passRate": e["passRate"], "stepPassRate": e["stepPassRate"], "executedRate": e["executedRate"],
              "counts": e["counts"], "retest": sum(1 for r in e["runs"] if r["status"] != "PASS"),
              "file": e["file"]} for e in executions]

    return {
        "summary": summary,
        "executions": executions,
        "trend": trend,
        "areas": areas_out,
        "tests": sorted(tests.values(), key=lambda t: (-t["score"], t["area"], t["key"])),
        "retestOrder": [t["key"] for t in retest_all],
    }


_KEY = re.compile(r"^[A-Za-z0-9]+-\d+$")


def test_detail(key: str, reports: list[dict]) -> dict | None:
    if not _KEY.match(key):
        return None
    out = []
    for rep in sorted(reports, key=lambda r: (r["ts"] or "", r["modified"])):
        for run in rep["runs"]:
            if run["key"] == key:
                out.append({
                    "execId": rep["id"], "platform": rep["platform"], "file": rep["file"], "build": rep["build"],
                    "ts": rep["ts"], "status": run["status"], "assignee": run["assignee"], "executedBy": run["executedBy"],
                    "startedOn": run["startedOn"], "finishedOn": run["finishedOn"], "defects": run["defects"],
                    "evidences": run["evidences"], "comment": run["comment"], "description": run["description"],
                    "preCondition": run["preCondition"], "steps": run["steps"], "requirements": run["requirements"],
                    "testSets": run["testSets"], "stepCounts": run["stepCounts"],
                })
    return {"key": key, "runs": out} if out else None
