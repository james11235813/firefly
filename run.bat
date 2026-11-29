@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import sys" >nul 2>&1
    if errorlevel 1 goto :brokenenv
)
if not exist ".venv\Scripts\python.exe" (
    echo First start: creating Python environment, this takes a few minutes...
    python -m venv .venv || goto :nopython
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
)
start "" ".venv\Scripts\pythonw.exe" -m sonicfire
exit /b 0

:nopython
echo Python 3.10+ is required: https://www.python.org/downloads/ (tick "Add to PATH")
pause
exit /b 1

:fail
echo Installing packages failed.
pause
exit /b 1

:brokenenv
echo This Python environment no longer works, often because the folder was copied from another PC.
echo Install Python 3.10+ and recreate .venv, then install requirements.txt.
pause
exit /b 1
