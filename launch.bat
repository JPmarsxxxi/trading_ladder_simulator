@echo off
cd /d "%~dp0"
start "Trading Ladder Server" uvicorn server:app
timeout /t 2 /nobreak >nul
start http://localhost:8000
