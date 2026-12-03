$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
$cli = Join-Path $root 'mumu_capture.py'

if (-not [Console]::IsOutputRedirected) {
    try { $Host.UI.RawUI.WindowTitle = 'MuMu 通用抓包与日志' } catch {}
}

if ($args.Count -gt 0) {
    & $py $cli capture @args
    exit $LASTEXITCODE
}

Write-Host '=== MuMu 模拟器通用抓包与日志工具 ===' -ForegroundColor Cyan
& $py $cli devices
if ($LASTEXITCODE -ne 0) {
    Write-Host '请先启动 MuMu 模拟器并确认 ADB 可连接。' -ForegroundColor Yellow
    exit $LASTEXITCODE
}

$pkg = Read-Host '目标包名（直接回车 = 自动使用当前前台应用）'
$label = Read-Host '本次录制标签（如 online_reward，可留空）'
$hostFilter = Read-Host '域名过滤关键字（多个用逗号分隔，留空 = 抓取全部）'

$cliArgs = @($cli, 'capture')
if ($pkg -and $pkg.Trim()) { $cliArgs += @('--package', $pkg.Trim()) }
if ($label -and $label.Trim()) { $cliArgs += @('--label', $label.Trim()) }
if ($hostFilter -and $hostFilter.Trim()) { $cliArgs += @('--host-filter', $hostFilter.Trim()) }

& $py @cliArgs
exit $LASTEXITCODE
