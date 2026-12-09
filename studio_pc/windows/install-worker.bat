@echo off
rem Run once on the studio PC: the service then starts by itself at every login (minimised).
rem It also opens port 8770 to the office network (private networks only) so the team can open the library.
cd /d "%~dp0..\.."
if not exist studio_pc\settings.local.json (
  echo studio_pc\settings.local.json is missing. On the studio Mac run:  scripts/cloud.sh pc-settings
  echo and save what it prints as studio_pc\settings.local.json, then run this again.
  pause & exit /b 1
)
.venv\Scripts\python.exe -m studio_pc status
if errorlevel 1 (echo Fix the problem above first. & pause & exit /b 1)
schtasks /Create /TN "Arivihan Studio PC" /TR "cmd /c start \"Arivihan studio PC\" /min \"%~dp0worker.bat\"" /SC ONLOGON /RL LIMITED /F
if errorlevel 1 (echo Could not create the task. & pause & exit /b 1)
netsh advfirewall firewall show rule name="Arivihan Studio PC library" >nul 2>&1
if errorlevel 1 (
  netsh advfirewall firewall add rule name="Arivihan Studio PC library" dir=in action=allow protocol=TCP localport=8770 profile=private >nul 2>&1
  if errorlevel 1 (
    echo.
    echo Note: opening port 8770 needs an administrator. Right-click install-worker.bat, "Run as administrator",
    echo or the library works only on this PC itself.
  )
)
schtasks /Run /TN "Arivihan Studio PC"
echo.
echo Done: the studio PC service is running and will start by itself at every login.
echo Its window is minimised on the taskbar; its log is in the archive folder, _logs\studio_pc.log
pause
