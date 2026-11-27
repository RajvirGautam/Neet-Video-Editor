@echo off
rem One-time setup on Windows: Python venv, then ffmpeg + whisper.cpp (CUDA build if there is an
rem NVIDIA GPU, CPU build otherwise) + the model, then a check. No admin rights needed.
rem Safe to run again: it skips what is there and resumes an interrupted download.
setlocal enableextensions
cd /d "%~dp0"
chcp 65001 >nul

set "PY="
for %%V in (3.12 3.13 3.11 3.10) do (
  if not defined PY (
    py -%%V -c "import venv, ensurepip" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys, venv, ensurepip; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,13) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo Python 3.12 not found. Installing it for this user with winget...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  py -3.12 -c "import venv" >nul 2>&1 && set "PY=py -3.12"
)
if not defined PY (
  echo.
  echo Could not find or install Python. Install Python 3.12 from https://www.python.org/downloads/
  echo ^(tick "Add python.exe to PATH"^), then run setup.bat again.
  pause
  exit /b 1
)
echo Using %PY%

if not exist .venv\Scripts\python.exe (
  %PY% -m venv .venv || goto :fail
)
.venv\Scripts\python -m pip install --quiet --upgrade pip || goto :fail
.venv\Scripts\python -m pip install --quiet -r requirements.txt || goto :fail
if not exist config\settings.local.json echo {}> config\settings.local.json

.venv\Scripts\python -m fanpages setup || goto :fail
echo.
echo Ready. Next: edit config\settings.local.json (data_dir, footage_roots, machine_name) if this PC
echo shares work with others, then double-click worker.bat or run:  fp worker --loop
pause
exit /b 0

:fail
echo.
echo Setup stopped with an error (see above). Fix it and run setup.bat again; finished parts are kept.
pause
exit /b 1
