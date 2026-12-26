# Project Documentation Rules (Non-Obvious Only)

- `areas.json` contains runtime keyword dictionaries and concept mappings that dictate how `coverage.py` and `analytics.py` categorize test executions and release note items.
- Generated test cases are explicitly stamped with `[ENTWURF]` and are classified as unverified drafts until reviewed by human testers.
- `settings.json` is purely a local runtime configuration file containing user-selected directory paths; it is ignored by git and auto-generated on first save if missing.
