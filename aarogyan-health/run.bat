@echo off
cd /d "%~dp0"
py -3.12 --version >nul 2>nul
if not errorlevel 1 (
  py -3.12 run.py
) else (
  py -3 run.py
)
if errorlevel 1 echo Startup failed. Install Python 3.12 and see START-HERE.txt.
pause
