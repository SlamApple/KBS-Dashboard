# Project Coding Rules (Non-Obvious Only)

- When generating `.docx` files in `generator.py`, assemble WordprocessingML XML directly inside a `zipfile.ZipFile` archive. Do not add `python-docx` dependencies.
- Text normalization in `coverage.py` and `analytics.py` converts German umlauts (`ä->ae`, `ö->oe`, `ü->ue`, `ß->ss`) and strips non-ASCII symbols via custom mapping before concept matching.
- Retest priority scoring is calculated deterministically in `analytics.py` using weighted step/defect additions (Critical >= 50, High >= 30, Medium >= 15).
- Always include `from __future__ import annotations` at the top of all Python files.
- Ensure all HTTP POST handlers in `server.py` validate origin with `_check_origin()` and respect `MAX_BODY` payload limits.
- Parsers must be fault-tolerant: corrupt or unexpected structures should produce warnings or empty sets, never unhandled exceptions that terminate the server or watcher.
