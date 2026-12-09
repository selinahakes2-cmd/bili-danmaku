# install-startup.ps1 - put a launcher in the current user's Startup folder.
# No admin rights, no scheduled task, no registry: one .cmd file in
# %APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
# Remove with uninstall-startup.ps1 (or just delete that file).
$ErrorActionPreference = 'Stop'
$Root    = Split-Path -Parent $PSScriptRoot
$Start   = [Environment]::GetFolderPath('Startup')
$Starter = Join-Path $Start 'BiliDanmaku.cmd'
$PsAll   = Join-Path $PSScriptRoot 'start-all.ps1'

if (-not (Test-Path -LiteralPath $PsAll)) { throw "missing $PsAll" }

$body = @"
@echo off
rem auto-start the bilibili danmaku collector (created by install-startup.ps1)
start "" /min powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "$PsAll"
"@

Set-Content -LiteralPath $Starter -Value $body -Encoding ASCII
Write-Host "installed: $Starter" -ForegroundColor Green
Write-Host "it runs at every logon. remove it with  uninstall-startup.cmd" -ForegroundColor DarkGray
