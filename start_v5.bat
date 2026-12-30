@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY_EXE=.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=..\live-sketch-studio\.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"
echo [Live Sketch Studio v5] Starting server at http://127.0.0.1:8766 ...
"%PY_EXE%" run.py --port 8766 --open
pause
