@echo off
rem Builds the Windows program:  dist\UMJobHelper\UMJobHelper.exe
rem Run it from this folder (double-click it, or type build_exe.bat). It takes several minutes.
rem Needs the project's virtual environment (.venv) plus the packages in requirements-exe.txt:
rem     .venv\Scripts\python.exe -m pip install -r requirements-exe.txt
setlocal
cd /d "%~dp0"

set PY=.venv\Scripts\python.exe
if not exist "%PY%" (
  echo Can't find %PY% - create the virtual environment first.
  exit /b 1
)

rem --noconsole        no black command window (the program prints to UMJobHelper.log instead)
rem --icon             the briefcase logo, for the .exe file and the taskbar
rem --add-data         the templates and static files (CSS, JS, icons) go inside the program
rem --collect-*        pull in the parts PyInstaller can't find on its own: our apps (Django loads
rem                    them by name), WhiteNoise (a middleware named in settings_exe.py) and the
rem                    window library. --collect-data brings each app's non-Python files too
rem                    (for example jobfinder\scraper\companies.json). model2vec (semantic matching)
rem                    has a compiled part (model2vec_rs), tokenizers, and huggingface_hub for the
rem                    model download; --collect-all / --copy-metadata bring all of them. The model
rem                    itself is not bundled: refresh_jobs downloads it next to the program.
"%PY%" -m PyInstaller launcher.py --name UMJobHelper --noconfirm --clean --noconsole ^
  --icon static\icons\app.ico ^
  --add-data "templates;templates" --add-data "static;static" ^
  --collect-submodules accounts --collect-submodules jobfinder --collect-submodules documents ^
  --collect-submodules django_project --collect-submodules whitenoise --collect-all webview ^
  --collect-data accounts --collect-data jobfinder --collect-data documents ^
  --collect-all model2vec --collect-all model2vec_rs --collect-all tokenizers --copy-metadata model2vec ^
  --collect-submodules huggingface_hub --copy-metadata huggingface_hub
if errorlevel 1 (
  echo Build failed.
  exit /b 1
)

rem PyInstaller copies db.sqlite3 into the program. That is YOUR database (accounts and password
rem hashes), so remove it. The program makes a fresh, empty one the first time it runs.
del /q "dist\UMJobHelper\_internal\db.sqlite3" 2>nul
del /q "dist\UMJobHelper\db.sqlite3" 2>nul
del /q "dist\UMJobHelper\_internal\db.sqlite3-*" "dist\UMJobHelper\_internal\match_index.npz" 2>nul

echo.
echo Done: dist\UMJobHelper\UMJobHelper.exe
echo Before zipping the folder to share it, run the program once ONLY if you want to test it,
echo then delete db.sqlite3 (and -wal, -shm), match_index.npz, models, media, secret_key.txt, UMJobHelper.log and webview-data from it.
