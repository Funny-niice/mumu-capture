@echo off
cd /d "%~dp0"
if "%~1"=="" (
  start "MuMu Install Cert" powershell.exe -NoProfile -ExecutionPolicy Bypass -NoExit -File "%~dp0scripts\install-cert.ps1"
  exit /b 0
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install-cert.ps1" %*
