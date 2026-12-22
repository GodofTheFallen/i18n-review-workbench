@echo off
chcp 65001 >nul
cd /d "%~dp0"
python "%~dp0server.py" --host :: --port 18765 --open
if errorlevel 1 pause
