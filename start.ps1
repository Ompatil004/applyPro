param(
    [switch]$LocalOnly,
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Host "Virtual environment not found. Run setup first." -ForegroundColor Red
    exit 1
}

if (-not (Test-Path ".\frontend\dist\index.html")) {
    Write-Host "Building frontend..." -ForegroundColor Cyan
    Push-Location ".\frontend"
    npm run build
    Pop-Location
}

$BindHost = if ($LocalOnly) { "127.0.0.1" } else { "0.0.0.0" }

Write-Host "Starting AutoApply Dashboard..." -ForegroundColor Green
Write-Host "  Host PC: http://127.0.0.1:$Port" -ForegroundColor Cyan
if (-not $LocalOnly) {
    $lanIps = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notmatch "^(127\.|169\.254\.)" } |
        Select-Object -ExpandProperty IPAddress -Unique
    foreach ($ip in $lanIps) {
        Write-Host "  Phone / LAN: http://${ip}:$Port" -ForegroundColor Yellow
    }
    Write-Host "  Tip: Click 'Open on Phone' in the dashboard for a scannable QR code & PIN lock." -ForegroundColor Gray
}

Start-Process "http://127.0.0.1:$Port"
& ".\.venv\Scripts\python.exe" -m uvicorn backend.main:app --host $BindHost --port $Port
