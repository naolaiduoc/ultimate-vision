@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting VeloDesk Remote Desktop...
".venv\Scripts\python.exe" -m velodesk.app %*
if errorlevel 1 pause
