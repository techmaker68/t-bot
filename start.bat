@echo off
REM ── XAU Scalper — one-click launcher for Windows (VPS or local) ──────────────
REM Creates the virtualenv on first run, installs deps, then starts the dashboard.
REM Make sure the MetaTrader 5 terminal is already open and logged in first.

cd /d "%~dp0"

if not exist ".venv\Scripts\activate.bat" (
    echo Creating virtual environment...
    python -m venv .venv
)

call ".venv\Scripts\activate.bat"

echo Installing / updating dependencies...
python -m pip install --upgrade pip >nul
pip install -r requirements.txt

echo Starting dashboard...
python dashboard.py

REM Keep the window open if the server exits, so you can read any error.
echo.
echo Dashboard stopped. Press any key to close.
pause >nul
