# AGENTS.md

This file provides guidance to agents when working with code in this repository.

## Commands
- Run server: `python server.py --open` (or run `start.bat`)
- Custom flags: `python server.py --folder "<dir>" --releases "<dir>" --testcases "<dir>" --port 8765`
- Quick syntax/import check: `python -m py_compile server.py analytics.py coverage.py generator.py release_parser.py report_parser.py sources.py testcases.py`
- Test individual module: `python -c "import coverage; print(coverage.CONCEPTS.keys())"`
- Install dependencies: `pip install -r requirements.txt` (only `pdfplumber` is required)

## Non-Obvious Project Conventions
- **Zero Third-Party DOCX / Web Dependencies**: Uses Python standard library `http.server.ThreadingHTTPServer`. `.docx` reading and writing (in `report_parser.py`, `testcases.py`, `generator.py`) use standard library `zipfile` and `xml.etree.ElementTree` directly — do not introduce `python-docx`, Flask, or FastAPI.
- **Graceful PDF Degradation**: If `pdfplumber` is not installed, all features except reading release-notes PDFs continue working without crashing.
- **File Watcher & Settle Time**: `sources.FolderWatch` polls directories every 2s with a 1.5s settle-time check (`SETTLE_SECONDS`) to avoid reading half-copied files. `areas.json` is reloaded on file modification without restart.
- **Client Cache Invalidation**: `server.py` sets `INSTANCE = os.urandom(4).hex()` on boot; clients poll `/api/version` and force full reload on instance changes.
- **Security Validation**: File paths must be absolute local paths unless `SMOKE_ALLOW_UNC=1` is set. Mutating HTTP endpoints enforce `Host` and `Origin` header validation against `127.0.0.1`/`localhost`.
- **Text Normalization**: Matching in `coverage.py` converts German umlauts (`ä->ae`, `ö->oe`, `ü->ue`, `ß->ss`) and normalizes case/punctuation. Draft cases are prefixed with `[ENTWURF]`.
