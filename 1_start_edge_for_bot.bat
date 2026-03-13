@echo off
cd /d "%~dp0"
echo ============================================
echo   STEP 1: Start Edge for the bot
echo ============================================
echo.
echo Closing any open Edge windows...
taskkill /IM msedge.exe /F 2>nul
if %errorlevel% equ 0 (echo Edge processes closed.) else (echo No Edge was running.)
timeout /t 2 /nobreak >nul

echo.
echo Starting Edge with remote debugging (port 9222)...
set "EDGE1=C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
set "EDGE2=C:\Program Files\Microsoft\Edge\Application\msedge.exe"
if exist "%EDGE1%" (start "" "%EDGE1%" --remote-debugging-port=9222) else if exist "%EDGE2%" (start "" "%EDGE2%" --remote-debugging-port=9222) else (echo Edge not found. Edit this file with your msedge.exe path. & pause & exit /b 1)

echo Waiting for Edge to open...
timeout /t 5 /nobreak >nul
echo.
echo Edge is ready for the bot.
echo.
echo If the applicator still says "Could not connect", check:
echo   - This window ran from the project folder and you saw "Starting Edge with remote debugging"
echo   - One Edge window is open (the one that just started)
echo   - In another browser, open http://127.0.0.1:9222 to confirm the debug port is open
echo.
echo >>> Now run the applicator or "Apply to Dice" from the app.
echo.
pause
