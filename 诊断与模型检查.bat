@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
if not exist ".venv\Scripts\python.exe" (
    echo [Error] .venv not found. Please run the launcher first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -m voice_flow.main --check
set "RC=%errorlevel%"
echo.
pause
endlocal & exit /b %RC%
