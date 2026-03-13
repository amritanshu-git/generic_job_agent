# Restart Streamlit app: stop any running instance, then start fresh
$ErrorActionPreference = "SilentlyContinue"
$projectRoot = $PSScriptRoot

# Stop any Streamlit process (Python running streamlit)
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*streamlit*run*" } | ForEach-Object {
    Write-Host "Stopping Streamlit (PID $($_.ProcessId))..."
    Stop-Process -Id $_.ProcessId -Force
    Start-Sleep -Seconds 1
}

Set-Location $projectRoot
& .\venv\Scripts\Activate.ps1
Write-Host "Starting Streamlit (UI opens in Chrome so Edge is free for the bot)..."
Write-Host "Open http://localhost:8501 in Chrome if it does not open." -ForegroundColor Cyan
Write-Host "Press Ctrl+C to stop." -ForegroundColor Yellow
streamlit run app.py
