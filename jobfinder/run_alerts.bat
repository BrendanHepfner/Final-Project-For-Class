@echo off
REM Runs due saved searches once (for Windows Task Scheduler). New matches appear in the Alerts tab / email.
cd /d "%~dp0"
.venv\Scripts\python -m app.run_alerts
