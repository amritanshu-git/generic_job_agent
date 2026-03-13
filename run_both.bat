@echo off
cd /d "%~dp0"
set "ROOT=%~dp0"

REM Start Streamlit (UI) — no browser auto-opens; open http://localhost:8501 yourself in any browser
start "Streamlit - Job Applicant" cmd /k "cd /d "%ROOT%" && "%ROOT%venv\Scripts\activate.bat" && streamlit run app.py"

REM Start Applicator bot (connects to Edge from start_edge_for_bot.bat)
start "Applicator Bot" cmd /k "cd /d "%ROOT%" && "%ROOT%venv\Scripts\activate.bat" && python run_applicator.py"

echo Streamlit and Applicator Bot started.
echo Open http://localhost:8501 in any browser for the UI. Run start_edge_for_bot.bat first for the bot.
pause
