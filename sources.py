"""Configurable data sources: persisted settings (validated) and a generic, crash-proof folder watcher.

Security notes (folder paths are user input):
  * only absolute paths to *existing directories* are accepted, canonicalised with resolve()
  * UNC / device paths are refused unless SMOKE_ALLOW_UNC=1 (avoids accidental SMB connections)
  * the app only ever *reads* files with a fixed extension whitelist and never returns raw file content or paths
    outside the configured folders to the browser
  * the settings file is written atomically and contains nothing but three folder paths
"""
from __future__ import annotations

import json
import logging
import os
import string
import threading
import time
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("smoke-dashboard")

KEYS = ("smokeDir", "releaseDir", "testcaseDir")
MAX_PATH_LEN = 480
SETTLE_SECONDS = 1.5
RETRY_SECONDS = 10.0
MAX_FILE_BYTES = 500 * 1024 * 1024


class SettingsError(ValueError):
    """Message is safe to show to the user."""


def validate_dir(value: Any, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise SettingsError(f"{label}: please enter a folder path")
    raw = value.strip().strip('"')
    if len(raw) > MAX_PATH_LEN or "\x00" in raw or any(ord(c) < 32 for c in raw):
        raise SettingsError(f"{label}: invalid path")
    if (raw.startswith("\\\\") or raw.startswith("//")) and os.environ.get("SMOKE_ALLOW_UNC") != "1":
        raise SettingsError(f"{label}: network (UNC) paths are not allowed - map the share to a drive letter first")
    p = Path(raw)
    if not p.is_absolute():
        raise SettingsError(f"{label}: please enter an absolute path (e.g. C:\\Reports)")
    try:
        p = p.resolve(strict=True)
    except (OSError, RuntimeError):
        raise SettingsError(f"{label}: the folder does not exist or is not accessible") from None
    if not p.is_dir():
        raise SettingsError(f"{label}: this path is not a folder")
    if not os.access(p, os.R_OK):
        raise SettingsError(f"{label}: the folder is not readable")
    return p


class Settings:
    def __init__(self, path: Path, defaults: dict[str, Path]):
        self.path = path
        self.defaults = {k: Path(v) for k, v in defaults.items()}
        self.lock = threading.Lock()
        self.values: dict[str, Path] = dict(self.defaults)
        self.load_error = ""
        self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            self.load_error = "settings.json could not be read - defaults are used"
            log.warning(self.load_error)
            return
        if not isinstance(data, dict):
            return
        for k in KEYS:
            if isinstance(data.get(k), str) and data[k].strip():
                try:       # a saved folder that disappeared is kept as configured but flagged by the watcher
                    self.values[k] = Path(data[k].strip())
                except (OSError, ValueError):
                    pass

    def update(self, payload: Any) -> dict[str, Path]:
        if not isinstance(payload, dict):
            raise SettingsError("Invalid request")
        labels = {"smokeDir": "Smoke test reports", "releaseDir": "Release notes", "testcaseDir": "Test cases"}
        new = dict(self.values)
        for k in KEYS:
            if k in payload:
                new[k] = validate_dir(payload[k], labels[k])
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            try:
                tmp.write_text(json.dumps({k: str(new[k]) for k in KEYS}, indent=2, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError:
                log.exception("Cannot write settings")
                raise SettingsError("The settings could not be saved (is the application folder writable?)") from None
            self.values = new
            self.load_error = ""
        return new

    def reset(self) -> dict[str, Path]:
        with self.lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                raise SettingsError("The settings file could not be removed") from None
            self.values = dict(self.defaults)
            self.load_error = ""
        return self.values


def browse(path: str) -> dict:
    """List sub-folders for the folder picker in the settings page (names only, no files)."""
    if not path:
        if os.name == "nt":
            drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
            return {"path": "", "parent": None, "dirs": [{"name": d, "path": d} for d in drives]}
        path = os.path.expanduser("~")
    p = validate_dir(path, "Folder")
    dirs = []
    try:
        with os.scandir(p) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False) and not e.name.startswith((".", "$")):
                        dirs.append({"name": e.name, "path": str(Path(e.path))})
                except OSError:
                    continue
    except OSError:
        raise SettingsError("The folder cannot be listed") from None
    dirs.sort(key=lambda d: d["name"].lower())
    parent = str(p.parent) if p.parent != p else ("" if os.name == "nt" else None)
    return {"path": str(p), "parent": parent, "dirs": dirs[:400], "truncated": len(dirs) > 400}


class FolderWatch:
    """Polls one folder (non-recursive) for files with given extensions, parses new/changed files, tolerates broken ones."""

    def __init__(self, label: str, exts: tuple[str, ...], parser: Callable[[Path], Any], skip: Callable[[str], bool] | None = None):
        self.label, self.exts, self.parser, self.skip = label, exts, parser, skip
        self.folder: Path | None = None
        self.ok = False
        self.items: dict[str, Any] = {}
        self.sigs: dict[str, tuple] = {}
        self.errors: dict[str, dict] = {}
        self.pending: dict[str, tuple] = {}
        self.initial = True
        self.generation = 0

    def set_folder(self, folder: Path | None):
        if folder == self.folder:
            return False
        self.folder, self.ok = folder, False
        self.items.clear(); self.sigs.clear(); self.errors.clear(); self.pending.clear()
        self.initial = True
        self.generation += 1
        return True

    def _list(self) -> dict[str, tuple]:
        found: dict[str, tuple] = {}
        with os.scandir(self.folder) as it:
            for e in it:
                n = e.name
                if not n.lower().endswith(self.exts) or n.startswith(("~$", ".")) or (self.skip and self.skip(n)):
                    continue
                try:
                    if e.is_file():
                        st = e.stat()
                        found[n] = (st.st_size, st.st_mtime_ns)
                except OSError:
                    continue
        return found

    def scan(self) -> bool:
        changed = False
        now = time.monotonic()
        if self.folder is None:
            return False
        try:
            found, ok = self._list(), True
        except OSError:
            found, ok = {}, False
        if ok != self.ok:
            self.ok, changed = ok, True
        if not ok:
            return changed          # keep last known data while the folder is unavailable
        for n in [n for n in self.items if n not in found]:
            del self.items[n]; self.sigs.pop(n, None); changed = True
        for n in [n for n in self.errors if n not in found]:
            del self.errors[n]; changed = True
        for n in [n for n in self.pending if n not in found]:
            del self.pending[n]
        for n, sig in found.items():
            if self.sigs.get(n) == sig:
                continue
            if sig[0] > MAX_FILE_BYTES:
                self.errors[n] = {"message": "File too large", "sig": sig, "next": now + RETRY_SECONDS}
                changed = True
                continue
            prev = self.pending.get(n)
            if not self.initial:
                if prev is None or prev[0] != sig:
                    self.pending[n] = (sig, now)
                    continue
                if now - prev[1] < SETTLE_SECONDS:
                    continue
            err = self.errors.get(n)
            if err and err["sig"] == sig and now < err["next"]:
                continue
            try:
                self.items[n] = self.parser(self.folder / n)
                self.sigs[n] = sig
                self.errors.pop(n, None)
                self.pending.pop(n, None)
                log.info("%s loaded: %s", self.label, n)
            except Exception as exc:  # noqa: BLE001 - one broken file must never stop the watcher
                self.errors[n] = {"message": f"{type(exc).__name__}: {str(exc)[:160]}", "sig": sig, "next": now + RETRY_SECONDS}
                log.warning("%s: cannot parse %s: %s", self.label, n, exc)
            changed = True
        self.initial = False
        return changed

    def status(self) -> dict:
        return {"folder": str(self.folder) if self.folder else "", "ok": self.ok, "files": len(self.items),
                "errors": [{"file": f, "message": e["message"]} for f, e in sorted(self.errors.items())], "pending": sorted(self.pending)}
