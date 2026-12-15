@echo off
setlocal enabledelayedexpansion

cd /d "%~dp0"

echo ========================================================
echo   CADFlow - Construction PDF Cleaner ^& 1:1 CAD Exporter
echo   Windows Standalone Single-File .EXE Builder
echo ========================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.10+ not found in PATH. Please install Python first.
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/4] Creating virtual environment (.venv)...
    python -m venv .venv
)

call .venv\Scripts\activate.bat

echo [2/4] Installing dependencies and PyInstaller...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller

echo [3/4] Cleaning previous build artifacts...
if exist "build" rmdir /s /q build
if exist "dist" rmdir /s /q dist
if exist "CADFlow.spec" del /f /q CADFlow.spec
if exist "CADFlow.exe" del /f /q CADFlow.exe

echo [4/4] Building standalone CADFlow.exe directly in project root...
pyinstaller ^
    --noconfirm ^
    --clean ^
    --windowed ^
    --onefile ^
    --distpath "." ^
    --name "CADFlow" ^
    --icon "app\assets\logo.ico" ^
    --add-data "app\assets;app\assets" ^
    --collect-submodules "pikepdf" ^
    --collect-data "pikepdf" ^
    --collect-submodules "ezdxf" ^
    --collect-data "ezdxf" ^
    --hidden-import "pymupdf" ^
    --hidden-import "fitz" ^
    main.py

if errorlevel 1 (
    echo.
    echo [ERROR] Build failed! Check messages above.
    pause
    exit /b 1
)

if exist "build" rmdir /s /q build
if exist "CADFlow.spec" del /f /q CADFlow.spec

echo.
echo ========================================================
echo   BUILD SUCCESSFUL!
echo   Run directly: CADFlow.exe
echo ========================================================
pause
