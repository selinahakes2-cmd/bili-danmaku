@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 演示模式：不连数据库、不读 cookie、不联网，只用 demo\api 里的冻结快照
set DEMO_MODE=1
set BILI_PORT=5099
echo.
echo  [DEMO] http://127.0.0.1:5099   （Ctrl+C 退出）
echo.
".venv\Scripts\python.exe" app.py
pause
