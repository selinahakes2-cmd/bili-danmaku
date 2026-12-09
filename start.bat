@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   B站弹幕实时采集 - 启动中
echo ============================================
".venv\Scripts\python.exe" app.py
pause
