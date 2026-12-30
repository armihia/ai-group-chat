@echo off
setlocal
cd /d "%~dp0"
set "HOME_AI=%~dp0."
if not "%~1"=="" set "HOME_AI=%~f1"
set "PY=%HOME_AI%\.venv\Scripts\python.exe"
if defined AI_GROUP_PYTHON set "PY=%AI_GROUP_PYTHON%"
if not exist "%PY%" set "PY=python"
set "PYTHONUTF8=1"
chcp 65001 >nul
"%PY%" -B -X utf8 "%~dp0tools\update.py" "%HOME_AI%"
if errorlevel 1 (pause & exit /b 1)
pause
