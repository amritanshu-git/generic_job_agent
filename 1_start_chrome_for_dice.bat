@echo off
cd /d "%~dp0"
echo ============================================
echo   Start Chrome for Dice job search (Get Dice Jobs)
echo ============================================
echo.
echo Closing any Chrome windows that might be using the debug port...
taskkill /IM chrome.exe /F 2>nul
if %errorlevel% equ 0 (echo Chrome processes closed.) else (echo No Chrome was running.)
timeout /t 2 /nobreak >nul

echo.
echo Starting Chrome with remote debugging (port 9223)...
set "CHROME1=C:\Program Files\Google\Chrome\Application\chrome.exe"
set "CHROME2=C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
set "CHROME3=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
set "USERDATA=%~dp0chrome_dice_user_data"
if exist "%CHROME1%" (start "" "%CHROME1%" --remote-debugging-port=9223 --user-data-dir="%USERDATA%") else if exist "%CHROME2%" (start "" "%CHROME2%" --remote-debugging-port=9223 --user-data-dir="%USERDATA%") else if exist "%CHROME3%" (start "" "%CHROME3%" --remote-debugging-port=9223 --user-data-dir="%USERDATA%") else (echo Chrome not found. Expected one of: & echo   %CHROME1% & echo   %CHROME2% & echo   %CHROME3% & echo Edit this file with your chrome.exe path. & pause & exit /b 1)

echo Waiting for Chrome to open...
timeout /t 5 /nobreak >nul
echo.
echo Chrome is ready for Dice search.
echo.
echo In .env set: DICE_SEARCH_CDP_URL=http://127.0.0.1:9223
echo Keep Edge on 9222 for Apply. Then you can run search (Chrome) and apply (Edge) in parallel.
echo.
pause
