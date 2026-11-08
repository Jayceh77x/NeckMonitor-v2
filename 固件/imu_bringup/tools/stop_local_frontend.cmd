@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_local_frontend.ps1" -Stop
pause
