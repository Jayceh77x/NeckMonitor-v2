@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_local_backend.ps1" -Stop
pause
