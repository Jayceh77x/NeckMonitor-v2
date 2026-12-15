@echo off
setlocal
set "PYTHONUTF8=1"
if not defined NM_PYTHON set "NM_PYTHON=python"
if exist "%~dp0..\..\_tmp\wireless-lab\local.cmd" call "%~dp0..\..\_tmp\wireless-lab\local.cmd"
"%NM_PYTHON%" -B "%~dp0wireless_capture.py" %*
if errorlevel 1 (
  echo Wireless capture stopped with an error.
  pause
  exit /b 1
)
endlocal
