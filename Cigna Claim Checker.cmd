@echo off
setlocal
cd /d "%~dp0"
title Cigna Claim Checker
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" launch_cigna.py %*
) else (
    py -3 launch_cigna.py %*
)
if errorlevel 1 (
    echo.
    echo Cigna Claim Checker could not start. See the error above.
    echo Install Python 3.11 or newer and run: python -m pip install -r requirements.txt
    pause
)
