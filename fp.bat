@echo off
rem fp ^<command^>  - runs the pipeline with the projects own Python (fp --help)
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (echo Run setup.bat first.& exit /b 1)
chcp 65001 >nul
.venv\Scripts\python -m fanpages %*
