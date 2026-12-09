# uninstall-startup.ps1 - remove the logon launcher (does not touch data or the DB).
$ErrorActionPreference = 'Continue'
$Start   = [Environment]::GetFolderPath('Startup')
$Starter = Join-Path $Start 'BiliDanmaku.cmd'

if (Test-Path -LiteralPath $Starter) {
    Write-Host "removing: $Starter"
    Remove-Item -LiteralPath $Starter -Force
    if (Test-Path -LiteralPath $Starter) {
        Write-Host "FAILED to remove" -ForegroundColor Red
    } else {
        Write-Host "removed. the collector will no longer start by itself." -ForegroundColor Green
    }
} else {
    Write-Host "not installed: $Starter" -ForegroundColor DarkGray
}
