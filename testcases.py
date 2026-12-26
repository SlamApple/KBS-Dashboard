"""Reader for the test-case library: Tosca/Jira CSV exports and Word test specifications (.docx).

Output is a list of normalised cases:
  {id, title, file, kind, reqKeys, pre, steps:[{action, data, expected}], text, draft}
Everything is tolerant - a file without recognisable cases simply yields an empty list.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from pathlib import Path

from report_parser import _load_blocks  # docx access shared with the smoke report parser

MAX_CSV_BYTES = 50 * 1024 * 1024
KEY_IN_TEXT = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,7})\b")
TITLE_NUM = re.compile(r"^\d+(?:\.\d+)+\.?\s+\S")
TITLE_TC = re.compile(r"^(?:TC|TF|TESTFALL|Testfall)[\s\-_]*\d+\s*[:.\u2013\-]\s*\S", re.I)
DRAFT_RE = re.compile(r"^\s*\[(entwurf|draft)\]", re.I)
IGNORE_KEYS = {"UTF-8", "ISO-8859", "TC-001", "TC-01"}


def _short(s: str, n: int = 8) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:n]


def _keys(*texts: str) -> list[str]:
    out: list[str] = []
    for t in texts:
        for k in KEY_IN_TEXT.findall(t or ""):
            if k not in out and not re.match(r"^(TC|TF|TESTFALL|UTF|ISO)-", k):
                out.append(k)
    return out


def _finish(case: dict | None, cases: list[dict]):
    if not case:
        return
    if not case["steps"] and not case["pre"]:
        return
    case["text"] = " ".join([case["title"], case["pre"], case["scope"]] + [f"{s['action']} {s['expected']}" for s in case["steps"]])
    case["draft"] = bool(DRAFT_RE.match(case["title"])) or "review erforderlich" in case["text"].lower()
    case["reqKeys"] = _keys(case["title"], case["jira"], case["pre"])
    cases.append(case)


# ----------------------------------------------------------------------------- docx
def parse_docx_cases(path: Path) -> list[dict]:
    blocks = _load_blocks(path)
    cases: list[dict] = []
    cur: dict | None = None
    mode = ""
    stem = path.stem
    for typ, val in blocks:
        if typ == "p":
            t = val.strip()
            if not t:
                continue
            if TITLE_NUM.match(t) or TITLE_TC.match(t) or re.match(r"^Testfall\s+\d+\s*:", t, re.I):
                _finish(cur, cases)
                title = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", t) if TITLE_NUM.match(t) else t
                cur = {"id": f"{_short(path.name)}-{len(cases) + 1}", "title": title, "file": path.name, "kind": "docx",
                       "ref": f"{stem} \u00b7 {t.split()[0]}", "jira": "", "pre": "", "scope": "", "steps": []}
                mode = ""
                continue
            if cur is None:
                continue
            low = t.lower()
            if low.startswith("jira"):
                cur["jira"] += " " + t
                mode = ""
            elif low.startswith("vorbedingung") or low.startswith("precondition") or low.startswith("pre-condition"):
                rest = t.split(":", 1)[1].strip() if ":" in t else ""
                cur["pre"] = rest
                mode = "pre"
            elif low.startswith("testumfang") or low.startswith("testziel"):
                cur["scope"] += " " + (t.split(":", 1)[1].strip() if ":" in t else t)
                mode = "scope"
            elif low.startswith("testschritte") or low.startswith("test steps"):
                mode = ""
            elif mode == "pre":
                cur["pre"] = (cur["pre"] + " " + t).strip()
            elif mode == "scope":
                cur["scope"] += " " + t
        elif typ == "t" and cur is not None and val:
            hdr = [c.lower() for c in val[0]]
            ia = next((i for i, h in enumerate(hdr) if "aktion" in h or "testschritt" in h or "action" in h), None)
            if ia is None:
                continue
            ie = next((i for i, h in enumerate(hdr) if "erwartet" in h or "expected" in h), None)
            idt = next((i for i, h in enumerate(hdr) if "daten" in h or h == "data"), None)
            for row in val[1:]:
                def col(i):
                    return (row[i] if i is not None and i < len(row) else "").replace("\n", " ").strip()
                if col(ia) or col(ie):
                    cur["steps"].append({"action": col(ia), "data": col(idt), "expected": col(ie)})
    _finish(cur, cases)
    return cases


# ----------------------------------------------------------------------------- csv
def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_csv_cases(path: Path) -> list[dict]:
    if path.stat().st_size > MAX_CSV_BYTES:
        raise ValueError("CSV too large")
    text = _decode(path.read_bytes())
    rows: list[list[str]] = []
    for row in csv.reader(io.StringIO(text, newline=""), delimiter=","):
        if len(row) == 1:                       # Tosca export: whole record is one quoted cell with ';' inside
            row = next(csv.reader([row[0]], delimiter=";"), [])
        elif len(row) < 4:
            continue
        rows.append([c.strip() for c in row])
    if not rows:
        return []
    header = [c.lower() for c in rows[0]]

    def idx(*names, default=None):
        for i, h in enumerate(header):
            if any(n in h for n in names):
                return i
        return default

    if idx("summary") is None or idx("action") is None:       # not a test-case export
        return []
    i_sum, i_id, i_pre, i_act, i_exp = idx("summary"), idx("identifier", "test case id"), idx("pre-condition", "precondition"), idx("action"), idx("expected")
    groups: dict[str, dict] = {}
    for r in rows[1:]:
        def col(i):
            return r[i].strip() if i is not None and i < len(r) else ""
        title = col(i_sum)
        if not title:
            continue
        gid = col(i_id) or title
        g = groups.get((gid, title))
        if g is None:
            g = groups[(gid, title)] = {"id": f"{_short(path.name)}-{len(groups) + 1}", "title": title, "file": path.name, "kind": "csv",
                                        "ref": f"{path.stem} \u00b7 {col(i_id) or len(groups) + 1}", "jira": "", "pre": col(i_pre), "scope": "", "steps": []}
        g["steps"].append({"action": col(i_act), "data": "", "expected": col(i_exp)})
    cases: list[dict] = []
    for g in groups.values():
        _finish(g, cases)
    return cases


def parse_testcase_file(path: Path) -> list[dict]:
    ext = path.suffix.lower()
    if ext == ".docx":
        return parse_docx_cases(path)
    if ext == ".csv":
        return parse_csv_cases(path)
    return []


if __name__ == "__main__":  # python testcases.py file
    import json
    import sys
    for c in parse_testcase_file(Path(sys.argv[1])):
        print(json.dumps({k: c[k] for k in ("id", "title", "reqKeys", "draft")} | {"steps": len(c["steps"])}, ensure_ascii=False))
