@echo off
setlocal

cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.10+ not found. Please install Python from https://www.python.org/
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [CADFlow] First-time setup: creating virtual environment...
    python -m venv .venv
    call .venv\Scripts\activate.bat
    echo [CADFlow] Installing dependencies...
    python -m pip install --upgrade pip
    python -m pip install -r requirements.txt
) else (
    call .venv\Scripts\activate.bat
)

start "" ".venv\Scripts\pythonw.exe" main.py %*
