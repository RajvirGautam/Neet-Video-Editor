@echo off
rem The studio PC's service (PYQ checking, the archive on D:, the local library server), in a restart loop.
rem install-worker.bat runs this at every login. Exit code 3 = new code was pulled: start again at once.
title Arivihan studio PC
cd /d "%~dp0..\.."
set PYTHONUTF8=1
:loop
.venv\Scripts\python.exe -m studio_pc run
if %errorlevel%==3 goto loop
echo The studio PC service stopped. Starting it again in 15 seconds...
timeout /t 15 /nobreak >nul
goto loop
