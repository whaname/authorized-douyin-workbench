$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $ProjectRoot

$Workbench = Join-Path $ProjectRoot ".venv\Scripts\workbench.exe"
$BrowserDir = Join-Path $ProjectRoot ".tools\ms-playwright"
if (-not (Test-Path -LiteralPath $Workbench) -or -not (Test-Path -LiteralPath $BrowserDir)) {
    throw "尚未安装。请先运行: powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1"
}

Write-Host "工作台地址: http://127.0.0.1:8765"
Write-Host "仅监听本机。按 Ctrl+C 停止。"
& $Workbench serve --host 127.0.0.1 --port 8765

