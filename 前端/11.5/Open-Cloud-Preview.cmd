@echo off
setlocal
cd /d "%~dp0"
for /d %%D in ("%~dp0..\..\*") do if exist "%%~fD\deploy\Open-Review.cmd" set "REVIEW_CMD=%%~fD\deploy\Open-Review.cmd"
if not defined REVIEW_CMD exit /b 1
call "%REVIEW_CMD%"
if errorlevel 1 exit /b 1
set "VITE_API_BASE=/cloud"
set "VITE_DEVICE_ID=neck-001"
set "VITE_REPORT_DATE=2026-12-14"
set "VITE_REVIEW_URL=http://127.0.0.1:8802/review/session?device=neck-001&start=2026-12-14T00:29:56&end=2026-12-14T00:30:35"
set "VITE_DEMO_MODE=false"
set "VITE_LEGACY_CLOUD_AI=0"
if "%NECKMON_LEGACY_CLOUD_AI%"=="1" set "VITE_LEGACY_CLOUD_AI=1"
echo Open http://127.0.0.1:5174/ in your browser.
node.exe node_modules\vite\bin\vite.js --host 127.0.0.1 --port 5174 --strictPort
