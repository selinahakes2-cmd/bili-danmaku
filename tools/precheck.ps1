# Pre-commit checks: syntax -> unit tests -> compose syntax
# Called by the .cmd wrapper. Run alone: powershell -File tools\precheck.ps1
# Set NO_PAUSE=1 to skip the final key wait (CI / scripted use).
#
# NOTE: this file is ASCII-only on purpose. Its BOM gets dropped whenever the
# file is rewritten by tooling, and without a BOM PowerShell 5.1 reads it as
# GBK and mangles quoted strings (that bug cost an hour once already).

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }

Write-Host '==========================================' -ForegroundColor Cyan
Write-Host ' pre-check: syntax -> tests -> compose' -ForegroundColor Cyan
Write-Host '==========================================' -ForegroundColor Cyan
Write-Host ''

$failed = $false

Write-Host '[1/3] byte-compile (syntax)' -ForegroundColor Yellow
& $py -m compileall -q app.py db.py bili.py textmine.py sources.py config.py tools
if ($LASTEXITCODE -ne 0) { $failed = $true } else { Write-Host '      OK' -ForegroundColor Green }

if (-not $failed) {
    Write-Host '[2/3] unit tests (offline, no database)' -ForegroundColor Yellow
    $out = & $py -m unittest discover -s tests 2>&1
    $out | Select-String -Pattern 'Ran |FAILED|ERROR' | ForEach-Object { "      $($_.Line)" }
    if ($LASTEXITCODE -ne 0) { $failed = $true } else { Write-Host '      OK' -ForegroundColor Green }
}

if (-not $failed) {
    Write-Host '[3/3] docker compose config' -ForegroundColor Yellow
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        docker compose config --quiet
        if ($LASTEXITCODE -ne 0) { $failed = $true } else { Write-Host '      OK' -ForegroundColor Green }
    } else {
        Write-Host '      skipped: docker not installed' -ForegroundColor DarkGray
    }
}

Write-Host ''
if ($failed) {
    Write-Host 'FAILED - fix the checks above before committing.' -ForegroundColor Red
} else {
    Write-Host 'All checks passed.' -ForegroundColor Green
}

if (-not $env:NO_PAUSE) { Read-Host 'Press Enter to exit' | Out-Null }
if ($failed) { exit 1 } else { exit 0 }
