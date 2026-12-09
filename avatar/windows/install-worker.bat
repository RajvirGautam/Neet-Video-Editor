@echo off
rem Run once on the avatar PC: the worker then starts by itself at every login (minimised).
schtasks /Create /TN "Arivihan Avatar Worker" /TR "cmd /c start \"Arivihan avatar worker\" /min \"%~dp0worker.bat\"" /SC ONLOGON /RL LIMITED /F
if errorlevel 1 (echo Could not create the task. & pause & exit /b 1)
schtasks /Run /TN "Arivihan Avatar Worker"
echo.
echo Done: the avatar worker is running and will start by itself at every login.
echo Its window is minimised on the taskbar; its log is avatar\work\_worker.log
pause
