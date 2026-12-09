@echo off
rem ASCII-only on purpose: cmd parses batch files with the console code page,
rem so Chinese text here would corrupt the following characters.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\precheck.ps1" %*
exit /b %ERRORLEVEL%
