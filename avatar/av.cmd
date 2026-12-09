@echo off
rem avatar\av.cmd <command>: the avatar-reel kit, with the repos own Python
cd /d "%~dp0.."
if not exist .venv\Scripts\python.exe (echo Run setup first, see avatar\README.md & exit /b 1)
.venv\Scripts\python.exe -m avatar.kit %*
