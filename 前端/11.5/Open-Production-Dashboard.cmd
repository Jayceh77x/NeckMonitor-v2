@echo off
setlocal
set "DASHBOARD_URL=http://127.0.0.1:8804/review/dashboard/"
if not defined NECKMON_ECS_SSH_TARGET if exist "%~dp0..\..\_tmp\production-dashboard-ssh-target.txt" set /p "NECKMON_ECS_SSH_TARGET="<"%~dp0..\..\_tmp\production-dashboard-ssh-target.txt"
if not defined NECKMON_ECS_SSH_TARGET (
    echo Set NECKMON_ECS_SSH_TARGET to your authorized SSH user and host.
    exit /b 1
)
set "DASHBOARD_PROBE=$h=(curl.exe -s --max-time 2 -D - -o NUL $env:DASHBOARD_URL) -join [char]10; $h -match '(?m)^HTTP/\S+ 401\b' -and $h -match '(?im)^WWW-Authenticate: Basic realm=' -and $h -match '(?im)^X-Neckmon-Service: production-dashboard\s*$'"
call :check_dashboard
if not errorlevel 1 goto open_dashboard

netstat -ano -p tcp | findstr /R /C:":8804 .*LISTENING" >nul
if not errorlevel 1 (
    echo Port 8804 is occupied by an unverified listener.
    exit /b 1
)

powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $ssh=(Get-Command ssh.exe).Source; if($env:NECKMON_ECS_SSH_TARGET -notmatch '^[a-zA-Z0-9_.-]+@[a-zA-Z0-9_.-]+$'){exit 1}; $a=@('-N','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ExitOnForwardFailure=yes','-o','ConnectTimeout=5','-o','ServerAliveInterval=25','-L','127.0.0.1:8804:127.0.0.1:8081',$env:NECKMON_ECS_SSH_TARGET); $p=Start-Process $ssh -ArgumentList $a -WindowStyle Hidden -PassThru; $probe=[scriptblock]::Create($env:DASHBOARD_PROBE); for($i=0;$i -lt 8 -and !$p.HasExited;$i++){Start-Sleep -Milliseconds 700; if(&$probe){exit 0}}; if(!$p.HasExited){Stop-Process -Id $p.Id}; exit 1"
if errorlevel 1 (
    echo The authenticated production dashboard is unavailable. Check SSH and the saved host fingerprint.
    exit /b 1
)

:open_dashboard
echo %DASHBOARD_URL%
start "" "%DASHBOARD_URL%"
exit /b 0

:check_dashboard
powershell.exe -NoProfile -Command "$listener=Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 8804 -State Listen -ErrorAction SilentlyContinue; if(!$listener -or @($listener).Count -ne 1){exit 1}; $owner=Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $listener.OwningProcess); $target=[regex]::Escape($env:NECKMON_ECS_SSH_TARGET); if($owner.ExecutablePath -ne (Get-Command ssh.exe).Source -or $owner.CommandLine -notmatch '\s-L\s+127\.0\.0\.1:8804:127\.0\.0\.1:8081(?:\s|$)' -or $owner.CommandLine -notmatch ('\s' + $target + '(?:\s|$)')){exit 1}; $probe=[scriptblock]::Create($env:DASHBOARD_PROBE); if(&$probe){exit 0}; exit 1"
exit /b %errorlevel%
