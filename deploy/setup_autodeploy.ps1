# ============================================================================
#  setup_autodeploy.ps1  -  ONE-TIME setup on the Windows VPS.
#
#  Registers deploy/supervisor.py as a Scheduled Task that starts AT LOG ON
#  (so it runs in your interactive desktop session, where the MT5 terminals
#  live) and restarts itself on failure. The supervisor then launches the whole
#  fleet + the auto-deploy control page and keeps everything up - so a reboot or
#  a `git push` needs no manual pull / restart.
#
#  Run ONCE, from the repo root, in an elevated PowerShell:
#      .\deploy\setup_autodeploy.ps1
#  (it self-elevates if you forget). Re-run it any time to update the task.
#
#  PREREQUISITES (manual, cannot be scripted):
#    * The VPS auto-logs-in your user on boot (Windows: netplwiz / autologon),
#      otherwise a logon-triggered task never fires after an unattended reboot.
#    * Each account's MetaTrader 5 terminal auto-starts on log on and is already
#      logged in (put a shortcut in shell:startup). The bot attaches to the
#      running terminals; it does not launch or log them in.
# ============================================================================

$ErrorActionPreference = "Stop"

# --- self-elevate to Administrator (Register-ScheduledTask + firewall need it) ---
$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()
    ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host "Requesting administrator privileges..."
    Start-Process -FilePath "powershell.exe" `
        -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`"" -Verb RunAs
    exit
}

# --- resolve paths -----------------------------------------------------------
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path   # ...\deploy
$Root      = Split-Path -Parent $ScriptDir                     # repo root
$Supervisor = Join-Path $ScriptDir "supervisor.py"
$VenvPy    = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Write-Warning ".venv not found at $VenvPy - run start_all.bat / setup.bat first to create it."
    $sysPy = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $sysPy) { throw "No python found. Create the .venv first." }
    $VenvPy = $sysPy
    Write-Warning "Falling back to system python: $VenvPy"
}
if (-not (Test-Path $Supervisor)) { throw "supervisor.py not found at $Supervisor" }

$TaskName = "XAUBotSupervisor"
$User     = "$env:USERDOMAIN\$env:USERNAME"
Write-Host "Repo:       $Root"
Write-Host "Python:     $VenvPy"
Write-Host "Supervisor: $Supervisor"
Write-Host "Task user:  $User"
Write-Host ""

# The Auto-Deploy controls are served inside the Fleet Overview (port 4999),
# which setup.bat already opens in the firewall - no extra port needed here.

# --- register the scheduled task (AtLogOn, interactive, restart on failure) --
$action  = New-ScheduledTaskAction -Execute $VenvPy -Argument "`"$Supervisor`"" -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $User
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Highest

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal -Force | Out-Null
Write-Host "Scheduled task '$TaskName' registered (At log on, restart-on-failure)."
Write-Host ""

# --- start it now so you don't have to log off/on to test --------------------
Start-ScheduledTask -TaskName $TaskName
Write-Host "Started '$TaskName' now."
Write-Host ""
Write-Host "DONE."
Write-Host "Controls:      Fleet Overview -> Auto-Deploy section  (http://<this-vps>:4999)"
Write-Host "Watch it work: deploy\deploy.log   (or the log tail in that section)."
Write-Host ""
Write-Host "To remove later:  Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"
