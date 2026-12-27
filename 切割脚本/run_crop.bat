@echo off
chcp 65001 >nul
set "PY=C:\ProgramData\anaconda3\python.exe"
if not exist "%PY%" set "PY=C:\Users\17806\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
"%PY%" "%~dp0run.py" %*
if errorlevel 1 (
  echo.
  echo [ERROR] Run failed. See messages above.
  pause
)
