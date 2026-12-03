@echo off
setlocal
cd /d "%~dp0"
set "APP_PYTHON=.phase02\venv\Scripts\pythonw.exe"
if exist ".phase02\venv-cuda\Scripts\pythonw.exe" (
    nvidia-smi -L >nul 2>nul
    if not errorlevel 1 set "APP_PYTHON=.phase02\venv-cuda\Scripts\pythonw.exe"
    if not exist ".phase02\venv\Scripts\pythonw.exe" set "APP_PYTHON=.phase02\venv-cuda\Scripts\pythonw.exe"
)
if not exist "%APP_PYTHON%" (
    echo The project Python environment is missing.
    pause
    exit /b 1
)
start "" "%APP_PYTHON%" -B "%~dp0app.py"
