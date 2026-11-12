@echo off
REM JobFinder launcher for Windows: sets up a virtual environment on first run, then starts the app.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo First run: creating virtual environment...
    python -m venv .venv || (echo Python 3.10+ is required: https://www.python.org/downloads/ & pause & exit /b 1)
    .venv\Scripts\python -m pip install --upgrade pip >nul
    .venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
)
echo Starting JobFinder at http://localhost:8765  (close this window to stop)
start "" http://localhost:8765
.venv\Scripts\python -m uvicorn app.main:app --port 8765
