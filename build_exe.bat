@echo off
rem Builds the Windows program:  dist\UMJobHelper\UMJobHelper.exe  and  UMJobHelper-windows.zip
rem Run it from this folder (double-click it, or type build_exe.bat). It takes several minutes.
rem Needs the project's virtual environment (.venv) plus the packages in requirements-exe.txt:
rem     .venv\Scripts\python.exe -m pip install -r requirements-exe.txt
rem The build steps themselves are in build_app.py (also used for the Mac and Linux versions).
setlocal
cd /d "%~dp0"

set PY=.venv\Scripts\python.exe
if not exist "%PY%" (
  echo Can't find %PY% - create the virtual environment first.
  exit /b 1
)

"%PY%" build_app.py
