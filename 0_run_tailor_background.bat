@echo off
cd /d "%~dp0"
set "ROOT=%~dp0"
echo ============================================
echo   Run tailor / enhanced (background worker)
echo ============================================
echo.
echo Creates tailored and enhanced resumes (and cover letters) for jobs
echo in Tailoring that don't have them yet. Run after Proceed in the app.
echo.
"%ROOT%venv\Scripts\python.exe" "%ROOT%0_run_tailor_background.py"
echo.
pause
