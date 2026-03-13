@echo off
cd /d "%~dp0"
set "ROOT=%~dp0"

echo ============================================
echo   APPLY TO JOBS (one-click)
echo ============================================
echo.
echo Step 1: Closing any existing Edge so the bot can use it...
taskkill /IM msedge.exe /F 2>nul
timeout /t 2 /nobreak >nul

echo Step 2: Starting Edge for the bot...
set "EDGE1=C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
set "EDGE2=C:\Program Files\Microsoft\Edge\Application\msedge.exe"
if exist "%EDGE1%" (start "" "%EDGE1%" --remote-debugging-port=9222) else if exist "%EDGE2%" (start "" "%EDGE2%" --remote-debugging-port=9222) else (echo Edge not found. Edit this batch file with your msedge.exe path. & pause & exit /b 1)

echo Waiting for Edge to be ready...
timeout /t 6 /nobreak >nul

echo Step 3: Running the applicator...
echo.
"%ROOT%venv\Scripts\python.exe" "%ROOT%run_applicator.py"

echo.
pause
