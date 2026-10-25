@echo off
REM ===========================================================================
REM  XAU Scalper Bot - launch ALL instances + the overview (multi-account).
REM  Runs run_instances.py, which reads instances.json and starts one
REM  dashboard.py process per account + the overview page. Ctrl-C stops them all.
REM
REM  Prereqs (run setup.bat first):
REM    - .venv created with deps installed
REM    - instances.json filled in (name / terminal_path / port / magic per account)
REM    - each account's MetaTrader 5 terminal open and logged in
REM ===========================================================================
cd /d "%~dp0"

if not exist ".venv\Scripts\activate.bat" (
    echo  Virtual environment not found. Run  setup.bat  first.
    pause
    exit /b 1
)

call ".venv\Scripts\activate.bat"

if not exist "instances.json" (
    echo  instances.json not found.
    echo  Copy instances.json.example to instances.json and edit it, then re-run.
    pause
    exit /b 1
)

echo Launching all instances + overview...
echo ^(Each prints its URL. Open them, then press START. Ctrl-C here stops ALL.^)
echo(
python run_instances.py

echo(
echo All instances stopped. Press any key to close.
pause >nul
