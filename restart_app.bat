@echo off
cd /d "%~dp0"
powershell -ExecutionPolicy Bypass -File "%~dp0restart_app.ps1"
pause
