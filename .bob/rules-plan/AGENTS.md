# Project Architecture Rules (Non-Obvious Only)

- State management is centralized in `server.Store` protected by a `threading.RLock`. The background watcher thread calls `Store.scan()` every 2 seconds.
- Single-instance local app architecture: runs strictly on `127.0.0.1` and requires no database or persistent process beyond file cache in memory.
- Generation output is read-only restricted: `generator.py` only writes generated files directly to `testcaseDir` when explicitly requested via the web API.
