@echo off
cd /d "%~dp0"
python -c "import pdfplumber" 2>nul || (
  echo Installing required package pdfplumber ...
  python -m pip install --user -r requirements.txt
)
echo Starting Smoke Test Dashboard on http://127.0.0.1:8765 (Ctrl+C to stop)
python server.py --open %*
pause
