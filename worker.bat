@echo off
rem Double-click on Windows: transcribe everything new in this PCs footage, and keep watching.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (echo Run setup.bat first.& pause & exit /b 1)
chcp 65001 >nul
title Fan-Page Factory worker
.venv\Scripts\python -m fanpages worker --loop
pause
