"""Parser for Xray/Jira style "Test Execution" Word reports (.docx).

Standard library only (zipfile + ElementTree) so the dashboard needs no pip install.
The parser is tolerant: unknown layouts produce fewer details, never an exception for
missing optional content. Only structurally broken files raise.
"""
from __future__ import annotations

import hashlib
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_XML_BYTES = 300 * 1024 * 1024  # zip-bomb guard for word/document.xml

STATUSES = ("PASS", "FAIL", "TODO", "EXECUTING", "ABORTED")
_ALIASES = {"PASSED": "PASS", "FAILED": "FAIL", "TO DO": "TODO", "IN PROGRESS": "EXECUTING", "RUNNING": "EXECUTING"}

SECTIONS = {
    "Execution Defects": "defects",
    "Execution Evidences": "evidences",
    "Comment": "comment",
    "Test Description": "description",
    "Test Issue Attachments": "attachments",
    "Pre-Condition": "precondition",
    "Test Details": "details",
    "Requirements linked with this test": "requirements",
}

RUN_HEADING = re.compile(
    r"^(?P<project>.*?)\s*/\s*Test Execution:\s*(?P<exec>\S+)\s*/\s*Test:\s*(?P<key>\S+)\s*[-–]\s*(?P<title>.*)$"
)
EXEC_HEADING = re.compile(r"^Test Execution\s+(\S+)\s+Details$")
NUM_PREFIX = re.compile(r"^\d+(\.\d+)*\.?\s+")
KEY_RE = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")


def norm_status(value: str | None) -> str:
    s = (value or "").strip().upper()
    if not s:
        return "TODO"
    s = _ALIASES.get(s, s)
    return s if s in STATUSES else "OTHER"


def parse_date(value: str | None) -> str | None:
    value = (value or "").strip()
    for fmt in ("%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d-%m-%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            continue
    return None


# ----------------------------------------------------------------------------- docx access
def _par_text(p: ET.Element) -> str:
    parts: list[str] = []
    for el in p.iter():
        t = el.tag
        if t == W + "t":
            parts.append(el.text or "")
        elif t == W + "tab":
            parts.append("\t")
        elif t in (W + "br", W + "cr"):
            parts.append("\n")
    return "".join(parts)


def _cell_text(tc: ET.Element) -> str:
    lines = [_par_text(p).strip() for p in tc.findall(W + "p")]
    return "\n".join(line for line in lines if line)


def _blocks(parent: ET.Element):
    for ch in parent:
        tag = ch.tag
        if tag == W + "p":
            yield "p", _par_text(ch)
        elif tag == W + "tbl":
            yield "t", [[_cell_text(tc) for tc in tr.findall(W + "tc")] for tr in ch.findall(W + "tr")]
        elif tag == W + "sdt":
            content = ch.find(W + "sdtContent")
            if content is not None:
                yield from _blocks(content)


def _load_blocks(path: Path):
    with zipfile.ZipFile(path) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > MAX_XML_BYTES:
            raise ValueError("document.xml too large")
        with z.open(info) as fh:
            root = ET.parse(fh).getroot()
    body = root.find(W + "body")
    if body is None:
        raise ValueError("no document body")
    return list(_blocks(body))


# ----------------------------------------------------------------------------- filename
def describe_file(name: str) -> dict:
    stem = Path(name).stem
    low = stem.lower()
    if re.search(r"(?<![a-z])ios(?![a-z])", low):
        platform = "ios"
    elif "android" in low:
        platform = "android"
    else:
        platform = "unknown"
    rel = re.sub(r"(?i)^execution\s+smoke\s+epa\s*[-–]\s*", "", stem)
    rel = re.sub(r"(?i)(?<![a-z])(ios|android)(?![a-z])", " ", rel)
    rel = re.sub(r"(?i)(?<![a-z])kbs(?![a-z])", " ", rel)
    rel = re.sub(r"[\s\-_]+", " ", rel).strip() or stem
    label = " ".join(w[:1].upper() + w[1:] for w in rel.split(" "))
    return {"platform": platform, "release": label, "releaseKey": rel.lower()}


# ----------------------------------------------------------------------------- main parser
def _new_run(key: str, title: str = "") -> dict:
    return {
        "key": key, "rank": None, "summary": title.strip(), "type": "Manual", "reqCount": 0, "defCount": 0,
        "testSets": [], "assignee": "", "status": "TODO", "executedBy": "", "startedOn": None, "finishedOn": None,
        "defects": [], "evidences": 0, "comment": "", "description": "", "preCondition": "",
        "steps": [], "requirements": [],
    }


def parse_report(path: Path) -> dict:
    blocks = _load_blocks(path)
    meta: dict[str, str] = {}
    exec_key = ""
    project = ""
    reported_pct: dict[str, float] = {}
    overview: dict[str, dict] = {}
    details: dict[str, dict] = {}
    order: list[str] = []

    mode = "intro"
    cur: dict | None = None
    section: str | None = None
    texts: dict[str, list[str]] = {}

    def flush_texts():
        if cur is None:
            return
        cur["comment"] = "\n".join(texts.get("comment", [])).strip()
        cur["description"] = "\n".join(texts.get("description", [])).strip()
        cur["preCondition"] = "\n".join(texts.get("precondition", [])).strip()

    for kind, val in blocks:
        if kind == "p":
            t = val.replace("\xa0", " ").strip()
            if not t or "\t" in t:  # empty or table-of-contents line
                continue
            t_clean = NUM_PREFIX.sub("", t)
            m = RUN_HEADING.match(t_clean)
            if m:
                flush_texts()
                texts = {}
                mode, section = "detail", None
                project = project or m.group("project").strip()
                exec_key = exec_key or m.group("exec")
                key = m.group("key")
                cur = details.setdefault(key, _new_run(key, m.group("title")))
                cur["summary"] = cur["summary"] or m.group("title").strip()
                if key not in order:
                    order.append(key)
                continue
            m = EXEC_HEADING.match(t_clean)
            if m:
                exec_key = exec_key or m.group(1)
                continue
            if t_clean.startswith("Appendix"):
                flush_texts()
                cur, section = None, None
                continue
            if mode == "detail" and cur is not None:
                if t_clean in SECTIONS:
                    section = SECTIONS[t_clean]
                    continue
                if section == "evidences":
                    m2 = re.search(r"There are (\d+) Execution Evidences", t_clean)
                    if m2:
                        cur["evidences"] = int(m2.group(1))
                elif section in ("comment", "description", "precondition"):
                    texts.setdefault(section, []).append(t)
            else:
                m3 = re.match(r"Of the (\d+) Test Runs contained on (\S+?):?$", t_clean)
                if m3:
                    exec_key = exec_key or m3.group(2)
            continue

        # tables ----------------------------------------------------------------
        for row in val:
            if not row:
                continue
            first = row[0].strip()
            if mode == "intro":
                if len(row) == 2 and first in ("Description", "Begin Date", "End Date", "Revision", "Test Environments", "Test Plan"):
                    meta[first] = row[1].strip()
                elif first.startswith("TODO") and len(row) >= 2:
                    names = [x.strip() for x in first.split("\n")]
                    vals = [x.strip().rstrip("%").strip() for x in row[1].split("\n")]
                    for n, v in zip(names, vals):
                        try:
                            reported_pct[n] = float(v)
                        except ValueError:
                            pass
                elif len(row) >= 9 and first.isdigit() and KEY_RE.match(row[1].strip()):
                    key = row[1].strip()
                    ov = overview.setdefault(key, _new_run(key))
                    ov.update({
                        "rank": int(first), "summary": row[2].strip(), "type": row[3].strip() or "Manual",
                        "reqCount": _to_int(row[4]), "defCount": _to_int(row[5]),
                        "testSets": [x.strip() for x in re.split(r"[|\n]", row[6]) if x.strip()],
                        "assignee": row[7].strip(), "status": norm_status(row[8]),
                    })
                    if key not in order:
                        order.append(key)
                continue

            if cur is None:
                continue
            if section is None:
                if first == "Execution Status":
                    continue
                if len(row) >= 4 and (first.isupper() or norm_status(first) != "OTHER"):
                    cur["status"] = norm_status(first)
                    cur["assignee"] = row[1].strip()
                    cur["executedBy"] = row[2].strip()
                    cur["startedOn"] = parse_date(row[3])
                    cur["finishedOn"] = parse_date(row[4]) if len(row) > 4 else None
                continue
            if section == "defects":
                if first != "Key" and len(row) >= 2 and first:
                    cur["defects"].append({"key": first, "summary": row[1].strip()})
            elif section == "evidences":
                if first and first not in ("Name", "Key"):
                    cur["evidences"] = max(cur["evidences"], 1)
            elif section == "details":
                if len(row) >= 9 and first.isdigit():
                    cur["steps"].append({
                        "n": int(first), "action": row[1].strip(), "data": row[2].strip(), "expected": row[3].strip(),
                        "comment": row[5].strip(), "defects": [x.strip() for x in re.split(r"[,\n]", row[6]) if x.strip()],
                        "status": norm_status(row[8]),
                    })
            elif section == "requirements":
                if first != "Requirement Key" and len(row) >= 2 and first:
                    cur["requirements"].append({"key": first, "summary": row[1].strip()})
    flush_texts()

    # merge overview + details ---------------------------------------------------------
    runs: list[dict] = []
    for key in order:
        ov, de = overview.get(key), details.get(key)
        if ov and de:
            run = dict(de)
            for f in ("rank", "reqCount", "defCount", "testSets", "type"):
                run[f] = ov[f]
            run["summary"] = ov["summary"] or de["summary"]
            run["assignee"] = de["assignee"] or ov["assignee"]
            if not de["startedOn"] and not de["executedBy"]:
                run["status"] = ov["status"]
        else:
            run = dict(ov or de)
        run["reqCount"] = max(run["reqCount"], len(run["requirements"]))
        step_defects = {d for s in run["steps"] for d in s["defects"]}
        defect_keys = list(dict.fromkeys([d["key"] for d in run["defects"]] + sorted(step_defects)))
        run["defectKeys"] = defect_keys
        run["defCount"] = max(run["defCount"], len(defect_keys))
        known = {d["key"] for d in run["defects"]}
        for dk in defect_keys:
            if dk not in known:
                run["defects"].append({"key": dk, "summary": ""})
        c = {"PASS": 0, "FAIL": 0, "TODO": 0, "EXECUTING": 0, "ABORTED": 0, "OTHER": 0}
        for s in run["steps"]:
            c[s["status"]] += 1
        run["stepCounts"] = c
        runs.append(run)

    counts = {"PASS": 0, "FAIL": 0, "TODO": 0, "EXECUTING": 0, "ABORTED": 0, "OTHER": 0}
    for r in runs:
        counts[r["status"]] += 1
    counts["total"] = len(runs)

    starts = [r["startedOn"] for r in runs if r["startedOn"]]
    ends = [r["finishedOn"] for r in runs if r["finishedOn"]]
    st = path.stat()
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone().strftime("%Y-%m-%dT%H:%M:%S")
    fd = describe_file(path.name)
    return {
        "id": hashlib.sha1(path.name.encode("utf-8")).hexdigest()[:10],
        "file": path.name,
        **fd,
        "build": meta.get("Description", ""),
        "executionKey": exec_key,
        "testPlan": meta.get("Test Plan", ""),
        "project": project,
        "started": min(starts) if starts else None,
        "finished": max(ends) if ends else None,
        "ts": min(starts) if starts else (parse_date(meta.get("Begin Date")) or mtime),
        "modified": mtime,
        "size": st.st_size,
        "counts": counts,
        "reportedPct": reported_pct,
        "runs": runs,
    }


def _to_int(v: str) -> int:
    m = re.search(r"\d+", v or "")
    return int(m.group()) if m else 0


if __name__ == "__main__":  # quick manual check:  python report_parser.py file.docx
    import json
    import sys

    rep = parse_report(Path(sys.argv[1]))
    print(json.dumps({k: v for k, v in rep.items() if k != "runs"}, indent=2, ensure_ascii=False))
    print(len(rep["runs"]), "runs")
