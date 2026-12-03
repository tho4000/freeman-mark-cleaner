@echo off
setlocal
cd /d "%~dp0"
if not exist ".phase02\venv\pythonw.exe" (
    echo Freeman runtime is missing. Extract the entire ZIP before launching.
    pause
    exit /b 1
)
start "" "%~dp0.phase02\venv\pythonw.exe" -B "%~dp0portable_launcher.py"
