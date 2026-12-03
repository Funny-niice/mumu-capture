@echo off
cd /d "%~dp0"
if "%~1"=="" (
  start "MuMu Reset Proxy" powershell.exe -NoProfile -ExecutionPolicy Bypass -NoExit -File "%~dp0scripts\reset-proxy.ps1"
  exit /b 0
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\reset-proxy.ps1" %*
