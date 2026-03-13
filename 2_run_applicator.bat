@echo off
cd /d "%~dp0"
set "ROOT=%~dp0"
echo ============================================
echo   STEP 2: Run applicator bot
echo ============================================
echo.
echo Before this, you must have:
echo   1. Run 1_start_edge_for_bot.bat  (one Edge window is open)
echo   2. In the Streamlit app: job status = Queued (Approve for Bot clicked)
echo.
echo If you see "No jobs" below, open the app and Approve for Bot on a job.
echo If you see "Could not connect to Edge", run 1_start_edge_for_bot.bat first.
echo.
"%ROOT%venv\Scripts\python.exe" "%ROOT%run_applicator.py"
echo.
echo If a job ran, check the Edge window for the application form.
pause
