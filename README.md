# Smoke Test Dashboard

Local web app (Knappschaft ePA) that analyses
- the Xray/Jira "Test Execution" Word reports (smoke test results, trends, retest priorities) and
- the release notes of a release (PDF) against the existing test cases (**Release coverage**, regression recommendation,
  creation of draft test cases).

## Start
Double-click `start.bat` (installs the required package on first start), or run

    pip install -r requirements.txt
    python server.py --open

Python 3.10+. Open http://127.0.0.1:8765

Options: `--folder`, `--releases`, `--testcases` (default folders, env `SMOKE_REPORT_DIR`, `SMOKE_RELEASE_DIR`,
`SMOKE_TESTCASE_DIR`), `--settings <file>`, `--port <n>` (env `SMOKE_PORT`).
Without `pdfplumber` everything except reading release-notes PDFs keeps working (the Settings page shows a hint).

## Folders (Settings tab)
| Folder | Content | Default |
|---|---|---|
| Smoke test reports | Xray/Jira Test Execution `.docx` | `..\Material\Smoke Test Reports` |
| Release notes | release-notes PDF export, one per release | same as report folder |
| Test cases | Tosca/Jira `.csv` exports and Word test specifications `.docx` (generated cases can be saved here) | `..\Material` |

Folders are changed on the **Settings** page (folder browser included) and stored in `settings.json`; no restart needed.
Paths must be absolute local paths (network shares: map a drive letter, or set `SMOKE_ALLOW_UNC=1`).

## How it works
- All folders are checked every 2 s. New, changed or deleted files are picked up automatically; the browser refreshes itself
  and shows a notification. Half-copied or broken files are retried and reported in a banner without affecting the other data.
- Platform (iOS / Android) and release come from the smoke report file name. Reports of the same release form one trend point;
  a new release (e.g. `Beta2`) extends the trend. The newest report per platform is the "current" state.
- Retest score per test: failure (+50), regression (+20), recurring failure (+15), PASS with failed/unexecuted
  steps (+25/+15), linked defects (+10-20), platform disagreement (+10), unstable history (+10).
  Critical >= 50, High >= 30, Medium >= 15 (= retest).
- Functional areas are keyword based - edit `areas.json` (applied automatically, no restart).

## Release coverage
1. Every item of the release notes (features, fixed and open defects, branding) is reduced to topics (documents, consent,
   representatives, ...), German and English keywords.
2. It is compared with the smoke tests of the same release and with the test-case library. Result per item:
   *verified* (strong smoke match, passed) - *failing* - *test case exists* - *draft only* - *partly covered* - *no coverage*;
   *technical* (SDK/platform/branding: run the full smoke suite) and *outside ePA* (Sek IDP, eRP, TI-Messenger) are listed separately.
3. Areas are ranked by priority = uncovered changes (feature 3x, open defect 2x, fix 1x) + open defects + failing smoke tests,
   with concrete actions. Click an item for the drill-down (release note, matching tests with score and shared topics).
4. **Create test cases**: select items (all gaps, one area, individual rows), preview, download as Tosca/Jira CSV or Word,
   optionally also save into the test case folder (picked up automatically). Generated cases are rule based, marked `[ENTWURF]`
   and never count as verified - review them before use.

Next release: put the new PDF and its smoke reports into the folders. It appears in the release selector; the release is linked to the
smoke reports by its name (e.g. "Madrid Beta 1" <-> `2026_Madrid_Beta1`). To tune the assessment add topics in `areas.json`:

    "concepts": { "dokument": { "label": "Documents", "keywords": ["dokument", "upload"] } }

## Views
Overview | Release coverage | Retest (CSV export) | Areas | Trends | All tests | Reports | Settings.

## Security
Binds to 127.0.0.1 only, folders are read-only (only generated test cases are written, and only into the configured test case folder),
Host- and Origin-header checks for all POST requests, request size limit, strict CSP without inline scripts, all output escaped,
no stack traces or paths in error responses. `settings.json` holds only folder paths (do not commit it).
