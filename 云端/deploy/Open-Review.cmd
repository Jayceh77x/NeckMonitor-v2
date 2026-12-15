@echo off
setlocal
set "URL=http://127.0.0.1:8802/review/session"
call :check_review
if not errorlevel 1 (
    echo Review tunnel already running: %URL%
    exit /b 0
)

netstat -ano -p tcp | findstr /R /C:":8802 .*LISTENING" >nul
if not errorlevel 1 (
    echo Port 8802 is occupied by another listener. No process was changed.
    pause
    exit /b 1
)

if not defined NECKMON_ECS_SSH_TARGET if exist "%~dp0..\..\_tmp\production-dashboard-ssh-target.txt" set /p "NECKMON_ECS_SSH_TARGET="<"%~dp0..\..\_tmp\production-dashboard-ssh-target.txt"
if not defined NECKMON_ECS_SSH_TARGET (
    echo Set NECKMON_ECS_SSH_TARGET to your authorized SSH user and host.
    exit /b 1
)
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $ssh=(Get-Command ssh.exe).Source; if($env:NECKMON_ECS_SSH_TARGET -notmatch '^[a-zA-Z0-9_.-]+@[a-zA-Z0-9_.-]+$'){exit 1}; $a=@('-N','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ExitOnForwardFailure=yes','-o','ConnectTimeout=5','-o','ServerAliveInterval=25','-L','127.0.0.1:8802:127.0.0.1:8080',$env:NECKMON_ECS_SSH_TARGET); $p=Start-Process $ssh -ArgumentList $a -WindowStyle Hidden -PassThru; for($i=0;$i -lt 8 -and !$p.HasExited;$i++){Start-Sleep -Milliseconds 700; $h=curl.exe -s --max-time 2 -D - -o NUL '%URL%'; if($h -match '(?i)^WWW-Authenticate: Basic realm='){exit 0}}; if(!$p.HasExited){Stop-Process -Id $p.Id}; exit 1"
if errorlevel 1 (
    echo Tunnel unavailable. Check SSH access and the saved host fingerprint.
    pause
    exit /b 1
)
echo Review tunnel verified: %URL%
exit /b 0

:check_review
curl.exe -s --max-time 2 -D - -o NUL "%URL%" | findstr /I /B /C:"WWW-Authenticate: Basic realm=" >nul
exit /b %errorlevel%
