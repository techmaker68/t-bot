@echo off
REM ===========================================================================
REM  XAU Scalper Bot - ONE-SHOT SETUP for a fresh Windows machine
REM ---------------------------------------------------------------------------
REM  Clone the repo, open a terminal in this folder, and run:  setup.bat
REM  It will:
REM    1) find Python (or install Python 3.12 64-bit via winget if missing)
REM    2) create a local virtual environment (.venv)
REM    3) install the Python dependencies (MetaTrader5, Flask)
REM    4) verify the install
REM  Then you run the bot with:  start.bat
REM
REM  NOTE: you still need the MetaTrader 5 TERMINAL installed, open and logged
REM  in to your broker account - the Python package talks to that running
REM  terminal. This script sets up the Python side only.
REM ===========================================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo(
echo ===============================================================
echo   XAU Scalper Bot  -  one-shot setup
echo ===============================================================
echo(

REM --- 1) locate Python -------------------------------------------------------
set "PYLAUNCH="
where py >nul 2>&1 && set "PYLAUNCH=py -3"
if not defined PYLAUNCH ( where python >nul 2>&1 && set "PYLAUNCH=python" )

if not defined PYLAUNCH (
    echo Python was not found on this machine.
    where winget >nul 2>&1
    if errorlevel 1 (
        echo(
        echo  winget is not available, so Python cannot be auto-installed.
        echo  Please install Python 3.12 ^(64-bit^) manually from:
        echo       https://www.python.org/downloads/
        echo  IMPORTANT: tick "Add python.exe to PATH" in the installer,
        echo  then open a NEW terminal and run setup.bat again.
        echo(
        pause
        exit /b 1
    )
    echo Installing Python 3.12 ^(64-bit^) via winget...
    winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
    REM try to use the freshly installed interpreter without needing a new shell
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python31*") do if exist "%%D\python.exe" set "PYLAUNCH=%%D\python.exe"
    if not defined PYLAUNCH (
        echo(
        echo  Python is installed. Please CLOSE this window, open a NEW terminal
        echo  in this folder, and run setup.bat again so the new PATH is picked up.
        echo(
        pause
        exit /b 0
    )
)

echo Using Python:
%PYLAUNCH% --version
if errorlevel 1 (
    echo  Could not run Python. Open a new terminal and try again.
    pause
    exit /b 1
)
echo(

REM --- 2) create the virtual environment -------------------------------------
if not exist ".venv\Scripts\activate.bat" (
    echo Creating virtual environment  .venv ...
    %PYLAUNCH% -m venv .venv
    if errorlevel 1 (
        echo  Failed to create the virtual environment.
        pause
        exit /b 1
    )
) else (
    echo Virtual environment .venv already exists - reusing it.
)

call ".venv\Scripts\activate.bat"
if errorlevel 1 (
    echo  Could not activate the virtual environment.
    pause
    exit /b 1
)
echo(

REM --- 3) install dependencies -----------------------------------------------
echo Upgrading pip...
python -m pip install --upgrade pip
echo(
echo Installing dependencies from requirements.txt...
pip install -r requirements.txt
if errorlevel 1 (
    echo  Dependency install failed. See the messages above.
    echo  ^(MetaTrader5 needs 64-bit Python on Windows.^)
    pause
    exit /b 1
)
echo(

REM --- 4) verify --------------------------------------------------------------
echo Verifying install...
python -c "import MetaTrader5, flask, importlib.metadata as m; print('  OK  MetaTrader5', m.version('MetaTrader5')); print('  OK  Flask', m.version('flask'))"
if errorlevel 1 (
    echo  Verification failed - a dependency did not import.
    pause
    exit /b 1
)
echo(

REM --- 5) seed the multi-instance config -------------------------------------
REM  instances.json is per-machine and gitignored, so a fresh clone won't have it.
REM  Seed it from the committed template so run_instances.py has something to read.
if not exist "instances.json" (
    if exist "instances.json.example" (
        copy /y "instances.json.example" "instances.json" >nul
        echo Created instances.json from the template.
        echo   -^> EDIT instances.json: set each account's terminal_path + port
        echo      before launching multiple instances.
    ) else (
        echo  NOTE: no instances.json.example found - multi-instance config missing.
    )
) else (
    echo instances.json already present - keeping it.
)

echo(
echo ===============================================================
echo   SETUP COMPLETE.
echo(
echo   NEXT STEPS
echo   ----------
echo   1) MT5 terminals: install ONE MetaTrader 5 terminal per account
echo      ^(e.g. C:\MT5\acc1\terminal64.exe, C:\MT5\acc2\...^), open each
echo      and log it into its account. The Python lib is one-connection-
echo      per-process, so N accounts = N terminals = N instances.
echo   2) Edit  instances.json : name, terminal_path, port, magic for each
echo      account ^(+ overview_port, default 4999^).
echo   3) Check config.py ^(SYMBOL, STRATEGY, shared settings^).
echo(
echo   RUN:
echo     - ALL instances + overview (multi-account) :   start_all.bat
echo     - a SINGLE dashboard (one account/test)    :   start.bat
echo   Then open each dashboard URL ^(and the overview^) and press START.
echo ===============================================================
echo(
pause
endlocal
