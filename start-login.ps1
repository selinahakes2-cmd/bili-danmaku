$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

Write-Host ''
Write-Host '=== B 站弹幕爬虫 · 带登录态启动 ===' -ForegroundColor Cyan
Write-Host '把 F12 里抄到的 SESSDATA 粘贴到这里，回车。输入不会显示在屏幕上。' -ForegroundColor Gray
Write-Host '直接回车 = 匿名模式（覆盖率约 15-20%）。' -ForegroundColor DarkGray
Write-Host ''

$sec = Read-Host -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try   { $env:BILI_SESSDATA = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }

if (-not $env:BILI_SESSDATA) {
    Write-Host '未输入 -> 匿名模式启动（覆盖率约 15-20%）' -ForegroundColor Yellow
} elseif ($env:BILI_SESSDATA.Length -lt 20) {
    Write-Host ('只收到 ' + $env:BILI_SESSDATA.Length + ' 个字符，看起来不像 SESSDATA，按匿名模式启动。') -ForegroundColor Yellow
    $env:BILI_SESSDATA = ''
} else {
    Write-Host ('已注入 BILI_SESSDATA（' + $env:BILI_SESSDATA.Length + ' 字符），登录态生效后覆盖率可达 80-95%。') -ForegroundColor Green
}

# 端口占用检查：避免两份 Flask 抢 5000
$busy = Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    $owner = (Get-Process -Id $busy.OwningProcess -ErrorAction SilentlyContinue)
    Write-Host ''
    Write-Host ('端口 5000 已被占用（PID ' + $busy.OwningProcess + '  ' + $owner.ProcessName + '）。') -ForegroundColor Red
    Write-Host '先关掉那一份，或者直接在浏览器打开 http://127.0.0.1:5000 用现有的。' -ForegroundColor Red
    Read-Host '按回车退出'
    exit 1
}

Write-Host '正在启动 Flask（4 秒后自动打开浏览器）...' -ForegroundColor Cyan
Start-Process powershell -ArgumentList '-NoProfile','-Command','Start-Sleep 4; Start-Process "http://127.0.0.1:5000"' -WindowStyle Hidden

& (Join-Path $PSScriptRoot '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'app.py')
