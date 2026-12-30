$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $ProjectRoot

$UvVersion = "0.14.0"
$UvHash = "4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f"
$UvDir = Join-Path $ProjectRoot ".tools\bin"
$UvExe = Join-Path $UvDir "uv.exe"

if (-not (Test-Path -LiteralPath $UvExe)) {
    New-Item -ItemType Directory -Force -Path $UvDir | Out-Null
    $Archive = Join-Path ([System.IO.Path]::GetTempPath()) "uv-$UvVersion-x86_64-pc-windows-msvc.zip"
    Invoke-WebRequest `
        -Uri "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip" `
        -OutFile $Archive
    $ActualHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $Archive).Hash.ToLowerInvariant()
    if ($ActualHash -ne $UvHash) {
        throw "uv checksum mismatch: expected $UvHash, got $ActualHash"
    }
    $ExtractTo = Join-Path $ProjectRoot ".tools\uv-bootstrap"
    New-Item -ItemType Directory -Force -Path $ExtractTo | Out-Null
    Expand-Archive -LiteralPath $Archive -DestinationPath $ExtractTo -Force
    $DownloadedUv = Get-ChildItem -LiteralPath $ExtractTo -Recurse -Filter "uv.exe" | Select-Object -First 1
    if (-not $DownloadedUv) { throw "uv.exe was not found in the verified archive" }
    Copy-Item -LiteralPath $DownloadedUv.FullName -Destination $UvExe -Force
}

$env:UV_PYTHON_INSTALL_DIR = Join-Path $ProjectRoot ".tools\python"
$env:UV_CACHE_DIR = Join-Path $ProjectRoot ".cache\uv"
$env:UV_PYTHON_PREFERENCE = "only-managed"
& $UvExe sync --frozen --python 3.12
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }

$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $ProjectRoot ".tools\ms-playwright"
& (Join-Path $ProjectRoot ".venv\Scripts\python.exe") -m playwright install chromium
if ($LASTEXITCODE -ne 0) { throw "Browser installation failed" }

& (Join-Path $ProjectRoot ".venv\Scripts\workbench.exe") doctor
if ($LASTEXITCODE -ne 0) { throw "Workbench diagnostics failed" }

Write-Host "Installation complete. Start with: .\scripts\start.ps1"

