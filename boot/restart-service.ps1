# restart-service.ps1 - stop our Flask instance (only ours), then start everything again.
# Useful after saving a new SESSDATA: the cookie is read at process start, so a restart is required.
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot

function Port-Open($port) {
    try { return (New-Object System.Net.Sockets.TcpClient).ConnectAsync('127.0.0.1', $port).Wait(500) }
    catch { return $false }
}

# 只杀本项目的 app.py，别碰别人的 python
$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
         Where-Object { $_.CommandLine -and $_.CommandLine -like "*$Root*" -and $_.CommandLine -like '*app.py*' }
if ($procs) {
    foreach ($p in $procs) {
        Write-Host "stopping pid=$($p.ProcessId)" -ForegroundColor DarkGray
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
} else {
    Write-Host "no running app.py found" -ForegroundColor DarkGray
}

for ($i = 0; $i -lt 20; $i++) {
    if (-not (Port-Open 5000)) { break }
    Start-Sleep -Milliseconds 400
}

Write-Host "starting ..." -ForegroundColor Cyan
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'start-all.ps1')

Start-Sleep -Seconds 1
if (Port-Open 5000) {
    Write-Host ""
    Write-Host "OK  http://127.0.0.1:5000" -ForegroundColor Green
    try {
        $h = Invoke-WebRequest 'http://127.0.0.1:5000/api/health' -UseBasicParsing -TimeoutSec 5
        Write-Host $h.Content -ForegroundColor DarkGray
    } catch {}
} else {
    Write-Host "FAILED to open 5000 - see %LOCALAPPDATA%\bili-danmaku-boot.log" -ForegroundColor Red
}
