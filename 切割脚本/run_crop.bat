@echo off
chcp 65001 >nul
set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%~dp0..\_venv_app\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0run.py" %*
if errorlevel 1 (
  echo.
  echo [ERROR] Run failed. See messages above.
  pause
)
