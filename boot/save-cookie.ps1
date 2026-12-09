# save-cookie.ps1 - store SESSDATA once, encrypted with DPAPI (current Windows user only).
# The plain value is never written to disk, never echoed, never logged.
# Output file: <project>\.sessdata.dpapi  (readable only by this Windows account)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Out  = Join-Path $Root '.sessdata.dpapi'

Write-Host ""
Write-Host "Paste SESSDATA, then press Enter. Input is hidden." -ForegroundColor Cyan
Write-Host "Get it from: bilibili page -> F12 -> Application -> Cookies -> https://www.bilibili.com -> SESSDATA"
Write-Host ""

$sec = Read-Host -AsSecureString "SESSDATA"
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try { $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }

$len = 0
if ($plain) { $len = $plain.Length }
if ($len -lt 40) {
    Write-Host "Too short ($len chars) - that does not look like SESSDATA. Nothing saved." -ForegroundColor Red
    exit 1
}

$enc = ConvertFrom-SecureString -SecureString $sec
Set-Content -LiteralPath $Out -Value $enc -Encoding ASCII
$plain = $null
$sec = $null

Write-Host ""
Write-Host "Saved. length=$len  file=$Out" -ForegroundColor Green
Write-Host "Encrypted with DPAPI: only your Windows account on this machine can read it back."
Write-Host ""
Write-Host "Next: run  restart-service.cmd  (or just reboot - autostart picks it up)."
