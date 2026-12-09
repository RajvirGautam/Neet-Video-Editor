@echo off
rem The face checker's own Python environment, .venv-face (once per machine; safe to run again).
rem The face gate and the avatar kit's face check use FaceNet: torch + facenet-pytorch. Those pin
rem numpy below 2 and Pillow below 10.3, so they never go in .venv (that would break the fan-page
rem pipeline and Pillow's Hindi shaping). The gates and the kit find .venv-face by themselves.
rem About 1 GB (the CPU build of torch). Run setup.bat first.
setlocal enableextensions
cd /d "%~dp0"
chcp 65001 >nul

rem torch 2.2 has wheels for Python 3.10-3.12 (not 3.13)
set "PY="
for %%V in (3.12 3.11 3.10) do (
  if not defined PY (
    py -%%V -c "import venv, ensurepip" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys, venv, ensurepip; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,12) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo Python 3.12 not found. Run setup.bat first ^(it installs Python 3.12^), then run setup-face.bat again.
  pause
  exit /b 1
)
echo Using %PY%

if not exist .venv-face\Scripts\python.exe (
  %PY% -m venv .venv-face || goto :fail
)
.venv-face\Scripts\python -c "import torch, facenet_pytorch" >nul 2>&1 && (
  echo The face checker is already installed.
  goto :check
)
.venv-face\Scripts\python -m pip install --quiet --upgrade pip || goto :fail
rem the CPU build of torch (a GPU build is 2.5 GB and the face check doesn't need one); one command, so pip
rem can't swap torch for another build while it resolves facenet-pytorch
.venv-face\Scripts\python -m pip install --quiet torch==2.2.2 torchvision==0.17.2 facenet-pytorch==2.6.0 ^
  --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple || goto :fail

:check
echo.
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python -m gates doctor
) else (
  echo .venv is missing: run setup.bat, then python -m gates doctor
)
echo.
echo Done. The face checker is in .venv-face.
pause
exit /b 0

:fail
echo.
echo setup-face stopped with an error (see above). Fix it and run setup-face.bat again.
pause
exit /b 1
