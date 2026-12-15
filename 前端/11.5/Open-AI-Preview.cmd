@echo off
setlocal
cd /d "%~dp0"
for /d %%D in ("%~dp0..\..\*") do if exist "%%~fD\app\local_ai.py" set "LOCAL_AI_CLOUD=%%~fD"
if not defined LOCAL_AI_CLOUD exit /b 1
if not exist "%LOCAL_AI_CLOUD%\.venv\Scripts\python.exe" (
  echo Set up the cloud Python virtual environment before starting.
  exit /b 1
)
powershell.exe -NoProfile -Command "if (Get-NetTCPConnection -State Listen -LocalPort 8803,5175 -ErrorAction SilentlyContinue) { exit 1 }"
if errorlevel 1 (
  echo Stop the previous local AI preview using ports 8803 or 5175 before switching sources.
  exit /b 1
)
set "VITE_API_BASE=/local-data"
set "VITE_LOCAL_AI=1"
set "VITE_DEMO_MODE=false"
if defined NECKMON_AI_SOURCE goto sqlite
set "VITE_LOCAL_AI_SOURCE=demo"
set "VITE_DEVICE_ID=sim-001"
set "VITE_REPORT_DATE="
set "LOCAL_AI_DEEPSEEK_KEY="
start "NeckMonitor local AI service" /D "%LOCAL_AI_CLOUD%" ".venv\Scripts\python.exe" -m app.local_ai --demo --schedule --store ../_tmp/local-ai-preview.sqlite3
goto frontend
:sqlite
if not defined NECKMON_AI_DEVICE goto usage
if not defined NECKMON_AI_STORE goto usage
set "VITE_LOCAL_AI_SOURCE=sqlite"
set "VITE_DEVICE_ID=%NECKMON_AI_DEVICE%"
set "VITE_REPORT_DATE=%NECKMON_AI_REPORT_DATE%"
if "%NECKMON_AI_ENABLE_DEEPSEEK%"=="1" goto deepseek
set "LOCAL_AI_DEEPSEEK_KEY="
start "NeckMonitor local AI service" /D "%LOCAL_AI_CLOUD%" ".venv\Scripts\python.exe" -m app.local_ai --source "%NECKMON_AI_SOURCE%" --device "%NECKMON_AI_DEVICE%" --store "%NECKMON_AI_STORE%" --schedule --mode off
goto frontend
:deepseek
if not defined NECKMON_AI_VERIFIED_FIRMWARE goto modelusage
if not defined LOCAL_AI_DEEPSEEK_KEY goto modelusage
start "NeckMonitor local AI service" /D "%LOCAL_AI_CLOUD%" ".venv\Scripts\python.exe" -m app.local_ai --source "%NECKMON_AI_SOURCE%" --device "%NECKMON_AI_DEVICE%" --store "%NECKMON_AI_STORE%" --schedule --mode deepseek --verified-firmware "%NECKMON_AI_VERIFIED_FIRMWARE%"
:frontend
set "LOCAL_AI_DEEPSEEK_KEY="
echo Open http://127.0.0.1:5175/ in your browser.
node.exe node_modules\vite\bin\vite.js --host 127.0.0.1 --port 5175 --strictPort
exit /b %errorlevel%
:usage
echo Set NECKMON_AI_DEVICE and NECKMON_AI_STORE with an absolute path to a separate result database.
exit /b 2
:modelusage
echo DeepSeek requires NECKMON_AI_VERIFIED_FIRMWARE and a process-local LOCAL_AI_DEEPSEEK_KEY.
exit /b 2
