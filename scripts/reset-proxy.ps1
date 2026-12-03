$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
$cli = Join-Path $root 'mumu_capture.py'

if (-not [Console]::IsOutputRedirected) {
    try { $Host.UI.RawUI.WindowTitle = 'MuMu 还原代理' } catch {}
}

& $py $cli reset-proxy @args
exit $LASTEXITCODE
