@echo off
setlocal enabledelayedexpansion

echo ========================================================
echo   CADFlow - Construction PDF Cleaner & 1:1 CAD Exporter
echo   Windows Standalone .EXE Builder (PyInstaller)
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
if exist "dist\CADFlow" rmdir /s /q dist\CADFlow
if exist "CADFlow.spec" del /f /q CADFlow.spec

echo [4/4] Building standalone Windows executable (dist\CADFlow\CADFlow.exe)...
pyinstaller ^
    --noconfirm ^
    --clean ^
    --windowed ^
    --onedir ^
    --name "CADFlow" ^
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

echo.
echo ========================================================
echo   BUILD SUCCESSFUL!
echo   Run: dist\CADFlow\CADFlow.exe
echo ========================================================
pause
