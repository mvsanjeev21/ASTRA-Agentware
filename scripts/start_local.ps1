param(
    [switch]$SkipInit
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
    Write-Error "Create and populate .venv first (see README.md setup steps)."
    exit 2
}

Push-Location $root
try {
    if (-not $SkipInit) {
        & $python -m lifeops.cli init-demo
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
} finally {
    Pop-Location
}

$sandbox = Start-Process -FilePath $python `
    -ArgumentList @('-m', 'uvicorn', 'sandbox.api:app', '--host', '127.0.0.1', '--port', '8001') `
    -WorkingDirectory $root -PassThru
$backend = Start-Process -FilePath $python `
    -ArgumentList @('-m', 'uvicorn', 'lifeops.api:app', '--host', '127.0.0.1', '--port', '8000') `
    -WorkingDirectory $root -PassThru

Write-Output "Sandbox PID: $($sandbox.Id) (http://127.0.0.1:8001/health)"
Write-Output "Backend PID: $($backend.Id) (http://127.0.0.1:8000/health)"
Write-Output "Operator view: http://127.0.0.1:8000/ui"
Write-Output "Read OPERATOR_TOKEN from gitignored .env and paste it into the dashboard; it is never printed here."
