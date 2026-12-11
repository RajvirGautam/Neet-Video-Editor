@echo off
rem Run once on the avatar PC. The worker then starts by itself when the PC starts, before anyone signs in:
rem a Windows task one minute after start-up, as this account, with no password stored. Making that task
rem needs an administrator, so Windows asks for a "Yes". Without one, it starts at sign-in (Startup folder).
setlocal
set "TASK=Arivihan Avatar Worker"
set "LAUNCH=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Arivihan Avatar Worker.cmd"
if /i "%~1"=="elevated" goto elevated
powershell -NoProfile -Command "try { Start-Process -FilePath '%~f0' -ArgumentList 'elevated','%USERDOMAIN%\%USERNAME%' -Verb RunAs -Wait } catch { exit 1 }" >nul 2>&1
schtasks /Query /TN "%TASK%" >nul 2>&1
if errorlevel 1 goto startup
if exist "%LAUNCH%" del "%LAUNCH%"
echo Done: the avatar worker starts by itself when the PC starts (no sign-in needed).
echo It runs in the background without a window; its log is avatar\work\_worker.log
goto end

:elevated
set "RUNAS=%~2"
if "%RUNAS%"=="" set "RUNAS=%USERDOMAIN%\%USERNAME%"
schtasks /Create /TN "%TASK%" /TR "\"%~dp0worker.bat\"" /SC ONSTART /DELAY 0001:00 /RU "%RUNAS%" /NP /RL LIMITED /F
if errorlevel 1 (echo Could not make the start-up task. & pause & exit /b 1)
taskkill /FI "WINDOWTITLE eq Arivihan avatar worker*" /T /F >nul 2>&1
schtasks /Run /TN "%TASK%" >nul
exit /b 0

:startup
> "%LAUNCH%" echo @start "Arivihan avatar worker" /min "%~dp0worker.bat"
if not exist "%LAUNCH%" (echo Could not set it to start by itself. & pause & exit /b 1)
tasklist /FI "WINDOWTITLE eq Arivihan avatar worker*" 2>nul | find /i "cmd.exe" >nul || start "Arivihan avatar worker" /min "%~dp0worker.bat"
echo No administrator: the avatar worker starts at sign-in instead (Startup folder), minimised on the taskbar.
echo Its log is avatar\work\_worker.log

:end
pause
