@echo off
REM ===========================================================================
REM  XAU Scalper Bot - ONE-SHOT SETUP for a fresh Windows machine / VPS
REM ---------------------------------------------------------------------------
REM  Clone the repo, open a terminal in this folder, and run:
REM      .\setup.bat      (in PowerShell you MUST prefix with .\ )
REM
REM  It handles every edge case we hit setting up on a Windows Server VPS:
REM    - self-elevates to Administrator (needed for the fixes below)
REM    - clears the "installation forbidden by system policy" block (0x80070659)
REM    - finds Python, or installs Python 3.12 (winget, else silent download)
REM    - creates the .venv and installs deps (MetaTrader5, Flask)
REM    - verifies the install
REM    - seeds instances.json from the template
REM    - opens the dashboard ports (4999-5003) in Windows Firewall
REM
REM  Still manual (cannot be scripted): install + log in the MetaTrader 5 TERMINAL
REM  per account, and open the same ports in your VPS provider's own firewall.
REM ===========================================================================
setlocal enabledelayedexpansion

REM --- 0) elevate to Administrator (MSI-policy fix + firewall need it) --------
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Requesting administrator privileges...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

cd /d "%~dp0"

echo(
echo ===============================================================
echo   XAU Scalper Bot  -  one-shot setup  ^(Administrator^)
echo ===============================================================
echo(

REM --- 1) clear the Windows Installer block (fixes 0x80070659 on VPS) ---------
echo [1/6] Ensuring Windows Installer is not blocked by system policy...
reg add "HKLM\SOFTWARE\Policies\Microsoft\Windows\Installer" /v DisableMSI /t REG_DWORD /d 0 /f >nul 2>&1
reg add "HKCU\SOFTWARE\Policies\Microsoft\Windows\Installer" /v DisableMSI /t REG_DWORD /d 0 /f >nul 2>&1
echo       done.
echo(

REM --- 2) find Python; install it if missing ---------------------------------
echo [2/6] Locating Python...
set "PYLAUNCH="
where py >nul 2>&1 && set "PYLAUNCH=py -3"
if not defined PYLAUNCH ( where python >nul 2>&1 && set "PYLAUNCH=python" )

if not defined PYLAUNCH (
    echo       Python not found - installing Python 3.12 ^(64-bit^)...
    where winget >nul 2>&1
    if not errorlevel 1 (
        winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
    ) else (
        echo       winget not available - downloading from python.org...
        set "PYSETUP=%TEMP%\python-3.12.7-amd64.exe"
        powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue';[Net.ServicePointManager]::SecurityProtocol='Tls12';Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.7/python-3.12.7-amd64.exe' -OutFile '!PYSETUP!'"
        if not exist "!PYSETUP!" (
            echo  Download failed. Install Python 3.12 manually from
            echo  https://www.python.org/downloads/  ^(tick "Add python.exe to PATH"^),
            echo  then run  .\setup.bat  again.
            pause & exit /b 1
        )
        echo       installing Python silently ^(takes a minute^)...
        start /wait "" "!PYSETUP!" /quiet InstallAllUsers=1 PrependPath=1 Include_test=0
    )
    REM PATH is not refreshed in this session yet - locate the interpreter directly
    set "PYDIR="
    for /d %%D in ("%ProgramFiles%\Python31*") do if exist "%%D\python.exe" set "PYDIR=%%D"
    if not defined PYDIR for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python31*") do if exist "%%D\python.exe" set "PYDIR=%%D"
    if defined PYDIR (
        set "PATH=!PYDIR!;!PYDIR!\Scripts;%PATH%"
        set "PYLAUNCH=python"
    ) else (
        echo  Python installed but not yet on PATH. CLOSE this window, open a NEW
        echo  terminal in this folder, and run  .\setup.bat  again.
        pause & exit /b 0
    )
)
echo       using:
%PYLAUNCH% --version
echo(

REM --- 3) virtual environment ------------------------------------------------
echo [3/6] Creating the virtual environment ^(.venv^)...
if not exist ".venv\Scripts\activate.bat" (
    %PYLAUNCH% -m venv .venv
    if errorlevel 1 ( echo  Failed to create .venv & pause & exit /b 1 )
) else (
    echo       .venv already exists - reusing it.
)
call ".venv\Scripts\activate.bat"
if errorlevel 1 ( echo  Could not activate .venv & pause & exit /b 1 )
echo(

REM --- 4) dependencies -------------------------------------------------------
echo [4/6] Installing dependencies ^(MetaTrader5, Flask^)...
python -m pip install --upgrade pip
pip install -r requirements.txt
if errorlevel 1 (
    echo  Dependency install failed ^(MetaTrader5 needs 64-bit Python^).
    pause & exit /b 1
)
python -c "import MetaTrader5, flask, importlib.metadata as m; print('      OK  MetaTrader5', m.version('MetaTrader5')); print('      OK  Flask', m.version('flask'))"
if errorlevel 1 ( echo  Verification failed - a dependency did not import. & pause & exit /b 1 )
echo(

REM --- 5) seed the multi-instance config -------------------------------------
echo [5/6] Multi-instance config...
if not exist "instances.json" (
    if exist "instances.json.example" (
        copy /y "instances.json.example" "instances.json" >nul
        echo       created instances.json from the template - EDIT terminal_path/port per account.
    ) else (
        echo       NOTE: instances.json.example missing.
    )
) else (
    echo       instances.json already present - keeping it.
)
echo(

REM --- 6) open the dashboard ports in Windows Firewall -----------------------
echo [6/6] Windows Firewall ^(dashboard ports 4999-5003^)...
netsh advfirewall firewall show rule name="XAU Bot Dashboards" >nul 2>&1
if errorlevel 1 (
    set "FWIP="
    set /p "FWIP=      Enter YOUR public IP to allow only you [recommended], or Enter for ALL: "
    if defined FWIP (
        netsh advfirewall firewall add rule name="XAU Bot Dashboards" dir=in action=allow protocol=TCP localport=4999-5003 remoteip=!FWIP! >nul
        echo       rule added - reachable only from !FWIP!.
    ) else (
        netsh advfirewall firewall add rule name="XAU Bot Dashboards" dir=in action=allow protocol=TCP localport=4999-5003 >nul
        echo       rule added - OPEN TO ALL ^(lock to your IP later + set a strong password^).
    )
) else (
    echo       rule 'XAU Bot Dashboards' already exists - keeping it.
)

echo(
echo ===============================================================
echo   SETUP COMPLETE.
echo(
echo   STILL MANUAL ^(cannot be scripted^):
echo    - Install + open ONE MetaTrader 5 terminal per account, logged in
echo      ^(e.g. C:\MT5\acc1\terminal64.exe^). Point instances.json at each.
echo    - Open TCP 4999-5003 in your VPS PROVIDER's firewall too
echo      ^(their web control panel - separate from Windows Firewall^).
echo    - Change DASHBOARD_PASSWORD in config.py before exposing it.
echo(
echo   RUN:
echo     - ALL instances + overview :   .\start_all.bat
echo     - a SINGLE dashboard       :   .\start.bat
echo   Dashboards run only while that window stays open.
echo ===============================================================
echo(
pause
endlocal
