@echo off
chcp 65001 >nul
cd /d "%~dp0"
set BILI_SESSDATA=
start "" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-login.ps1"