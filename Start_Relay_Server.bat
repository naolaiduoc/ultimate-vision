@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting VeloDesk Standalone 9-Digit ID Relay Server on port 19780...
".venv\Scripts\python.exe" -m velodesk.app --relay-only --relay-port 19780
pause
