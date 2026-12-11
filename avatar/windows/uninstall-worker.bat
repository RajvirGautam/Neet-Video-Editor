@echo off
rem Stops the avatar worker from starting by itself (close its window, or end the task, to stop it now).
schtasks /Delete /TN "Arivihan Avatar Worker" /F >nul 2>&1
if errorlevel 1 schtasks /Query /TN "Arivihan Avatar Worker" >nul 2>&1 && (echo Removing the start-up task needs an administrator: right-click this file, "Run as administrator". & pause & exit /b 1)
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Arivihan Avatar Worker.cmd" >nul 2>&1
echo The avatar worker no longer starts by itself.
pause
