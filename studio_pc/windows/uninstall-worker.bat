@echo off
rem Stops the studio PC service from starting at login (close its window to stop it now). The archive stays.
schtasks /Delete /TN "Arivihan Studio PC" /F
netsh advfirewall firewall delete rule name="Arivihan Studio PC library" >nul 2>&1
echo While the service is off, the studio Mac takes over keeping the cloud under its storage limit.
pause
