@echo off
cd /d "%~dp0\.."
echo Starting Auto Job Pilot 24/7 on http://127.0.0.1:8765 ...
start "" "http://127.0.0.1:8765"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8765
