# start-all.ps1 - boot the danmaku collector after logon / reboot.
# Written for Windows PowerShell 5.1, ASCII only (no BOM issues).
# What it does:
#   1) make sure WSL Ubuntu-22.04 is alive and MySQL is listening on 3306
#   2) load SESSDATA from the DPAPI-encrypted file (if present) into the env
#   3) start Flask app.py hidden on port 5000
# Log: %LOCALAPPDATA%\bili-danmaku-boot.log
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$Log  = Join-Path $env:LOCALAPPDATA 'bili-danmaku-boot.log'

function L($msg) {
    $line = "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Add-Content -LiteralPath $Log -Value $line -Encoding UTF8
}

function Port-Open($port) {
    try {
        return (New-Object System.Net.Sockets.TcpClient).ConnectAsync('127.0.0.1', $port).Wait(700)
    } catch { return $false }
}

L "boot: begin (root=$Root)"

# ---------- 1) WSL keep-alive + MySQL ----------
if (-not (Port-Open 3306)) {
    $existing = Get-CimInstance Win32_Process -Filter "Name='wsl.exe'" -ErrorAction SilentlyContinue |
                Where-Object { $_.CommandLine -like '*sleep infinity*' }
    if (-not $existing) {
        L "mysql not up; starting WSL keep-alive"
        $arg = "-d Ubuntu-22.04 -u root -- bash -lc 'service mysql start; exec sleep infinity'"
        Start-Process -FilePath 'wsl.exe' -ArgumentList $arg -WindowStyle Hidden
    } else {
        L "keep-alive already running (pid=$($existing.ProcessId)), waiting for 3306"
    }
    $up = $false
    for ($i = 0; $i -lt 90; $i++) {
        if (Port-Open 3306) { $up = $true; break }
        Start-Sleep -Seconds 1
    }
    if ($up) { L "mysql ready on 3306" } else { L "WARN mysql still not listening after 90s" }
} else {
    L "mysql already listening"
}

# ---------- 2) SESSDATA (DPAPI, user-scoped) ----------
$CookieFile = Join-Path $Root '.sessdata.dpapi'
if (Test-Path -LiteralPath $CookieFile) {
    try {
        $raw = (Get-Content -LiteralPath $CookieFile -Raw).Trim()
        $sec = $raw | ConvertTo-SecureString -ErrorAction Stop
        $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
        try   { $env:BILI_SESSDATA = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
        L "cookie: loaded, length=$($env:BILI_SESSDATA.Length)"
    } catch {
        L "cookie: decrypt failed -> $($_.Exception.Message)"
    }
} else {
    L "cookie: none (anonymous mode)"
}

# ---------- 3) Flask ----------
if (Port-Open 5000) {
    L "flask already listening on 5000, nothing to do"
} else {
    $py = Join-Path $Root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $py)) { L "ERROR venv python missing: $py"; exit 1 }
    L "starting flask"
    Start-Process -FilePath $py -ArgumentList 'app.py' -WorkingDirectory $Root -WindowStyle Hidden
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 800
        if (Port-Open 5000) { break }
    }
    if (Port-Open 5000) { L "flask up on http://127.0.0.1:5000" } else { L "WARN flask did not open 5000" }
}
L "boot: done"
