@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist "runtime\python.exe" (
  echo Missing runtime. Download the Windows portable ZIP from GitHub Releases.
  pause
  exit /b 1
)
"runtime\python.exe" -B launcher.py %*
if errorlevel 1 (
  echo Startup failed. See the message above.
  pause
)
