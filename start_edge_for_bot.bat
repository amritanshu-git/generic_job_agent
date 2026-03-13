@echo off
REM Close ALL Edge windows first, then run this. It starts Edge with remote debugging for the bot.

set "EDGE1=C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
set "EDGE2=C:\Program Files\Microsoft\Edge\Application\msedge.exe"
if exist "%EDGE1%" (start "" "%EDGE1%" --remote-debugging-port=9222) else if exist "%EDGE2%" (start "" "%EDGE2%" --remote-debugging-port=9222) else (echo Edge not found. Edit this batch file with your msedge.exe path. & pause & exit /b 1)

timeout /t 4 /nobreak >nul
echo Edge started for bot. Now run the applicator.
