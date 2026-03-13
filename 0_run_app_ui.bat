@echo off
cd /d "%~dp0"
set "ROOT=%~dp0"
echo ============================================
echo   Starting Streamlit app (Job Applicant UI)
echo ============================================
echo.
echo Browser will open at http://localhost:8501 in a few seconds.
start cmd /c "timeout /t 5 /nobreak >nul & start http://localhost:8501"
"%ROOT%venv\Scripts\streamlit.exe" run "%ROOT%app.py" --server.port 8501
pause
