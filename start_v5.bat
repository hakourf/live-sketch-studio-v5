@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [Live Sketch Studio v5] Starting server at http://127.0.0.1:8766 ...
"..\live-sketch-studio\.venv\Scripts\python.exe" run.py --port 8766 --open
pause
