@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=%~dp0.venv\Scripts\python.exe"
if defined AI_GROUP_PYTHON set "PY=%AI_GROUP_PYTHON%"
if not exist "%PY%" set "PY=python"
"%PY%" start.py
if errorlevel 1 pause
