@echo off
rem Stops the avatar worker from starting at login (close its window to stop it now).
schtasks /Delete /TN "Arivihan Avatar Worker" /F
pause
