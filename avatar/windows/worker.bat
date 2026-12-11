@echo off
rem The avatar worker, in a restart loop. install-worker.bat runs this at every login.
title Arivihan avatar worker
cd /d "%~dp0..\.."
set PYTHONUTF8=1
:loop
.venv\Scripts\python.exe -m avatar.kit worker
echo The avatar worker stopped. Starting it again in 15 seconds...
ping -n 16 127.0.0.1 >nul
goto loop
