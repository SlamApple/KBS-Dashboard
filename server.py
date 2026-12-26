"""Smoke Test Dashboard - local web app.

Watches three configurable folders and serves an interactive dashboard on http://127.0.0.1:8765 :
  * smoke test reports   (Xray/Jira "Test Execution" Word reports, .docx)
  * release notes        (release-notes PDF export, .pdf)
  * test cases           (Tosca/Jira CSV exports and Word test specifications)
The folders are configured on the "Settings" page (stored in settings.json) or via command line / environment.

    python server.py                                   # defaults, see README
    python server.py --folder "D:\\reports" --port 9000
"""
from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import os
import re
import sys
import threading
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import analytics
import coverage
import generator
import release_parser
import testcases
from report_parser import parse_report
from sources import FolderWatch, Settings, SettingsError, browse

BASE = Path(__file__).resolve().parent
STATIC = BASE / "static"
DEFAULT_SMOKE = (BASE.parent / "Material" / "Smoke Test Reports").resolve()
DEFAULT_TESTCASES = (BASE.parent / "Material").resolve()
POLL_SECONDS = 2.0
MAX_BODY = 64 * 1024
MAX_SELECTION = 400

log = logging.getLogger("smoke-dashboard")
INSTANCE = os.urandom(4).hex()   # changes on every server start so open browsers reload their state


class Store:
    """Thread-safe cache of everything parsed from the three folders + derived state; refreshed by the watcher thread."""

    def __init__(self, settings: Settings, areas_file: Path):
        self.settings = settings
        self.areas_file = areas_file
        self.lock = threading.RLock()
        self.smoke = FolderWatch("Smoke report", (".docx",), parse_report)
        self.rel = FolderWatch("Release notes", (".pdf",), release_parser.parse_release_notes)
        self.tc = FolderWatch("Test cases", (".docx", ".csv"), lambda p: testcases.parse_testcase_file(p),
                              skip=lambda n: n.lower().startswith("execution smoke"))
        self.areas_sig: tuple | None = None
        self.state: dict = analytics.build_state([], analytics.load_areas(areas_file))
        self.coverage: dict[str, dict] = {}
        self.releases: list[dict] = []
        self.library: dict[str, dict] = {}
        self.version = 0
        self.last_scan = 0.0
        self.status: dict = {}
        self._apply_settings()

    # ------------------------------------------------------------------ scanning
    def _apply_settings(self) -> bool:
        v = self.settings.values
        a = self.smoke.set_folder(v["smokeDir"])
        b = self.rel.set_folder(v["releaseDir"])
        c = self.tc.set_folder(v["testcaseDir"])
        return a or b or c

    def scan(self) -> bool:
        with self.lock:                      # one scan at a time (watcher thread vs. settings save)
            changed = self._apply_settings()
            for w in (self.smoke, self.rel, self.tc):
                try:
                    changed |= w.scan()
                except Exception:  # noqa: BLE001 - never let one source stop the others
                    log.exception("Scan failed: %s", w.label)
            a_sig = self._areas_signature()
            if a_sig != self.areas_sig:
                self.areas_sig, changed = a_sig, True
            self.status = {"smoke": self.smoke.status(), "release": self.rel.status(), "testcase": self.tc.status()}
            if changed or self.version == 0:
                self._rebuild()
            self.last_scan = datetime.now().timestamp()
            return changed

    def _areas_signature(self):
        try:
            st = self.areas_file.stat()
            return (st.st_size, st.st_mtime_ns)
        except OSError:
            return None

    def _rebuild(self):
        areas = analytics.load_areas(self.areas_file)
        extra = coverage.load_extra_concepts(self.areas_file)
        reports = list(self.smoke.items.values())
        try:
            state = analytics.build_state(reports, areas)
        except Exception:  # noqa: BLE001
            log.exception("Analytics failed")
            return
        library, lib_index = [], {}
        for fname in sorted(self.tc.items):
            for case in self.tc.items[fname]:
                library.append(case)
                lib_index[case["id"]] = case
        cov: dict[str, dict] = {}
        for release in sorted(self.rel.items.values(), key=lambda r: (r["ts"] or "", r["file"])):
            try:
                cov[release["id"]] = coverage.release_coverage(release, reports, library, state, areas, extra)
            except Exception:  # noqa: BLE001 - a bad release file must not take the dashboard down
                log.exception("Coverage failed for %s", release["file"])
        self.state, self.coverage, self.library = state, cov, lib_index
        self.releases = [coverage.release_overview(c) for c in cov.values()]
        self.version += 1

    # ------------------------------------------------------------------ accessors
    def meta(self) -> dict:
        with self.lock:
            s = self.status.get("smoke") or {"folder": "", "ok": False, "files": 0, "errors": [], "pending": []}
            return {
                "instance": INSTANCE, "version": self.version, "folder": s["folder"], "folderOk": s["ok"], "files": s["files"],
                "lastScan": self.last_scan, "errors": s["errors"], "pending": s["pending"],
                "sources": self.status, "releases": len(self.releases),
            }

    def snapshot(self) -> dict:
        with self.lock:
            return {**self.state, "releases": self.releases, "meta": self.meta()}

    def detail(self, key: str) -> dict | None:
        with self.lock:
            reports = list(self.smoke.items.values())
        return analytics.test_detail(key, reports)

    def release(self, rid: str) -> dict | None:
        with self.lock:
            return self.coverage.get(rid)

    def libcase(self, cid: str) -> dict | None:
        with self.lock:
            c = self.library.get(cid)
            if not c:
                return None
            return {"id": c["id"], "title": c["title"], "file": c["file"], "ref": c.get("ref", ""), "pre": c["pre"], "draft": c["draft"],
                    "reqKeys": c["reqKeys"], "steps": c["steps"][:80]}

    def settings_view(self) -> dict:
        with self.lock:
            st = dict(self.status)
        v = self.settings.values
        return {
            "values": {k: str(p) for k, p in v.items()},
            "defaults": {k: str(p) for k, p in self.settings.defaults.items()},
            "status": st, "loadError": self.settings.load_error,
            "pdfSupport": release_parser.pdfplumber is not None,
            "settingsFile": self.settings.path.name,
        }

    def apply_settings(self, payload) -> dict:
        self.settings.update(payload)
        self.scan()            # apply immediately - the user sees the new folder status in the response
        return self.settings_view()

    def reset_settings(self) -> dict:
        self.settings.reset()
        self.scan()
        return self.settings_view()

    # ------------------------------------------------------------------ generation
    def generate(self, payload) -> tuple[dict, bytes | None, str, str]:
        """Returns (json_for_preview, file_bytes|None, filename, content_type)."""
        if not isinstance(payload, dict):
            raise SettingsError("Invalid request")
        rid = payload.get("releaseId")
        uids = payload.get("uids")
        fmt = payload.get("format", "csv")
        if not isinstance(rid, str) or not REL_RE.fullmatch(rid):
            raise SettingsError("Unknown release")
        if (not isinstance(uids, list) or not uids or len(uids) > MAX_SELECTION
                or not all(isinstance(u, str) and UID_RE.fullmatch(u) for u in uids)):
            raise SettingsError("Please select between 1 and %d items" % MAX_SELECTION)
        if fmt not in ("csv", "docx"):
            raise SettingsError("Unsupported format")
        cov = self.release(rid)
        if not cov:
            raise SettingsError("Unknown release")
        wanted = set(uids)
        items = [i for i in cov["items"] if i["uid"] in wanted and i["status"] != "technical"]
        if not items:
            raise SettingsError("None of the selected items can be turned into test cases")
        name = cov["release"]["name"]
        cases = [generator.build_case({**it, "release": name}, it.get("conceptIds", []), n) for n, it in enumerate(items, 1)]
        preview = {"count": len(cases), "steps": sum(len(c["steps"]) for c in cases), "cases": cases[:60], "release": name}
        if payload.get("preview"):
            return preview, None, "", ""
        prefix = re.sub(r"[^A-Z0-9]", "", generator.safe_name(name).upper())[:14] or "REL"
        base = f"Testfaelle_{generator.safe_name(name)}_{datetime.now().strftime('%Y%m%d')}"
        data = generator.to_tosca_csv(cases, prefix) if fmt == "csv" else generator.to_docx(cases, name)
        ctype = "text/csv; charset=utf-8" if fmt == "csv" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        saved = ""
        if payload.get("save"):
            folder = self.settings.values["testcaseDir"]
            if not self.tc.ok:
                raise SettingsError("The test case folder is not accessible - the file was not saved")
            for n in range(1, 100):
                fname = f"{base}{'' if n == 1 else '-' + str(n)}.{fmt}"
                try:
                    with open(folder / fname, "xb") as fh:
                        fh.write(data)
                    saved = fname
                    break
                except FileExistsError:
                    continue
                except OSError:
                    raise SettingsError("The file could not be saved in the test case folder (write protected?)") from None
            else:
                raise SettingsError("Too many files with this name in the test case folder")
        return {**preview, "saved": saved}, data, f"{base}.{fmt}", ctype


def watcher(store: Store, stop: threading.Event):
    while not stop.is_set():
        try:
            store.scan()
        except Exception:  # noqa: BLE001
            log.exception("Scan failed")
        stop.wait(POLL_SECONDS)


# ---------------------------------------------------------------------------- HTTP
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; form-action 'none'; base-uri 'none'",
}
KEY_RE = re.compile(r"^[A-Za-z0-9]{1,20}-\d{1,10}$")
REL_RE = re.compile(r"^[0-9a-f]{10}$")
CASE_RE = re.compile(r"^[0-9a-f]{8}-\d{1,6}$")
UID_RE = re.compile(r"^[a-z]{4,10}:[^:\x00-\x1f]{1,20}:[A-Z][A-Z0-9]+-\d{1,10}$")


def make_handler(store: Store, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}

    class Handler(BaseHTTPRequestHandler):
        server_version = "SmokeDashboard"
        sys_version = ""
        protocol_version = "HTTP/1.1"
        timeout = 20

        def log_message(self, fmt, *args):  # quiet access log
            log.debug("%s %s", self.address_string(), fmt % args)

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in {**SECURITY_HEADERS, **(extra or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, status: int = 200):
            self._send(status, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), "application/json; charset=utf-8")

        def _error(self, status: int, msg: str):
            self._json({"error": msg}, status)

        def do_HEAD(self):  # noqa: N802
            self.do_GET()

        def _guard(self) -> bool:
            if self.headers.get("Host", "") not in allowed_hosts:   # DNS-rebinding guard
                self._error(HTTPStatus.FORBIDDEN, "Forbidden")
                return False
            return True

        def _crash(self):
            log.exception("Request failed")
            try:
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Internal error")
            except OSError:
                pass

        def do_GET(self):  # noqa: N802
            try:
                if not self._guard():
                    return
                u = urlparse(self.path)
                path = unquote(u.path)
                if path == "/api/meta":
                    return self._json(store.meta())
                if path == "/api/state":
                    return self._json(store.snapshot())
                if path == "/api/settings":
                    return self._json(store.settings_view())
                if path == "/api/browse":
                    try:
                        return self._json(browse(parse_qs(u.query).get("path", [""])[0]))
                    except SettingsError as exc:
                        return self._error(HTTPStatus.BAD_REQUEST, str(exc))
                if path.startswith("/api/test/"):
                    key = path[len("/api/test/"):]
                    if not KEY_RE.match(key):
                        return self._error(HTTPStatus.BAD_REQUEST, "Invalid test key")
                    data = store.detail(key)
                    return self._json(data) if data else self._error(HTTPStatus.NOT_FOUND, "Unknown test")
                if path.startswith("/api/release/"):
                    rid = path[len("/api/release/"):]
                    if not REL_RE.match(rid):
                        return self._error(HTTPStatus.BAD_REQUEST, "Invalid release id")
                    data = store.release(rid)
                    return self._json(data) if data else self._error(HTTPStatus.NOT_FOUND, "Unknown release")
                if path.startswith("/api/case/"):
                    cid = path[len("/api/case/"):]
                    if not CASE_RE.match(cid):
                        return self._error(HTTPStatus.BAD_REQUEST, "Invalid case id")
                    data = store.libcase(cid)
                    return self._json(data) if data else self._error(HTTPStatus.NOT_FOUND, "Unknown test case")
                if path.startswith("/api/"):
                    return self._error(HTTPStatus.NOT_FOUND, "Not found")
                return self._static(path)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:  # noqa: BLE001
                self._crash()

        def _body(self):
            if "application/json" not in self.headers.get("Content-Type", ""):
                raise SettingsError("Invalid request")
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise SettingsError("Invalid request") from None
            if n <= 0 or n > MAX_BODY:
                raise SettingsError("Invalid request size")
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise SettingsError("Invalid request") from None

        def do_POST(self):  # noqa: N802
            try:
                if not self._guard():
                    return
                if self.headers.get("Origin", "") not in allowed_origins:      # CSRF guard - browsers always send Origin on POST
                    return self._error(HTTPStatus.FORBIDDEN, "Forbidden")
                path = unquote(urlparse(self.path).path)
                try:
                    if path == "/api/settings":
                        return self._json(store.apply_settings(self._body()))
                    if path == "/api/settings/reset":
                        self._body()
                        return self._json(store.reset_settings())
                    if path == "/api/generate":
                        preview, data, fname, ctype = store.generate(self._body())
                        if data is None:
                            return self._json(preview)
                        return self._send(200, data, ctype, {
                            "Content-Disposition": f'attachment; filename="{fname}"',
                            "X-Saved-As": preview.get("saved", "") or "", "X-Case-Count": str(preview["count"]),
                            "Access-Control-Expose-Headers": "X-Saved-As, X-Case-Count, Content-Disposition"})
                except SettingsError as exc:
                    return self._error(HTTPStatus.BAD_REQUEST, str(exc))
                return self._error(HTTPStatus.NOT_FOUND, "Not found")
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:  # noqa: BLE001
                self._crash()

        def _static(self, path: str):
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            target = (STATIC / rel).resolve()
            if STATIC not in target.parents or not target.is_file():
                return self._error(HTTPStatus.NOT_FOUND, "Not found")
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self._send(200, target.read_bytes(), ctype)

    return Handler


def main() -> int:
    ap = argparse.ArgumentParser(description="Smoke test report dashboard")
    ap.add_argument("--folder", default=os.environ.get("SMOKE_REPORT_DIR", str(DEFAULT_SMOKE)),
                    help="default folder with smoke test reports (.docx) (env SMOKE_REPORT_DIR)")
    ap.add_argument("--releases", default=os.environ.get("SMOKE_RELEASE_DIR"), help="default folder with release notes (.pdf); default = report folder")
    ap.add_argument("--testcases", default=os.environ.get("SMOKE_TESTCASE_DIR", str(DEFAULT_TESTCASES)), help="default folder with test cases (.csv/.docx)")
    ap.add_argument("--settings", default=os.environ.get("SMOKE_SETTINGS", str(BASE / "settings.json")), help="settings file (folders chosen on the Settings page)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("SMOKE_PORT", "8765")))
    ap.add_argument("--open", action="store_true", help="open the browser on start")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    mimetypes.add_type("application/javascript", ".js")
    smoke = Path(args.folder).resolve()
    defaults = {"smokeDir": smoke, "releaseDir": Path(args.releases).resolve() if args.releases else smoke, "testcaseDir": Path(args.testcases).resolve()}
    store = Store(Settings(Path(args.settings).resolve(), defaults), BASE / "areas.json")
    store.scan()
    stop = threading.Event()
    threading.Thread(target=watcher, args=(store, stop), daemon=True, name="watcher").start()

    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(store, args.port))
    except OSError as exc:
        log.error("Cannot start on port %d: %s (use --port)", args.port, exc)
        return 1
    httpd.daemon_threads = True
    url = f"http://127.0.0.1:{args.port}"
    for label, key in (("Smoke reports", "smokeDir"), ("Release notes", "releaseDir"), ("Test cases", "testcaseDir")):
        log.info("%-14s %s", label + ":", store.settings.values[key])
    log.info("Dashboard: %s   (Ctrl+C to stop)", url)
    if release_parser.pdfplumber is None:
        log.warning("pdfplumber is not installed - release notes cannot be read (pip install -r requirements.txt)")
    if args.open:
        import webbrowser
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
