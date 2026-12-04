@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "VENV_PYW=%~dp0.venv\Scripts\pythonw.exe"
set "MODEL_FILE=%~dp0models\sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17\model.int8.onnx"
set "VAD_FILE=%~dp0models\silero_vad.onnx"
set "PYTHONPATH=%~dp0src"

if not exist "%VENV_PY%" goto :setup_env
goto :check_models

:setup_env
echo [Init] Creating Python venv and installing dependencies...
where uv >nul 2>&1
if %errorlevel% equ 0 (
    uv venv .venv --python 3.11
    uv pip install --link-mode=copy --python "%VENV_PY%" -e .
) else (
    python -m venv .venv
    "%VENV_PY%" -m pip install -e .
)
if %errorlevel% neq 0 (
    echo [Error] Dependency install failed. Please check Python 3.11 and network.
    pause
    exit /b 1
)

:check_models
if not exist "%MODEL_FILE%" goto :download_models
if not exist "%VAD_FILE%" goto :download_models
goto :maybe_start_ollama

:download_models
echo [Init] Downloading offline Chinese ASR models...
"%VENV_PY%" -X utf8 -m voice_flow.model_downloader
if %errorlevel% neq 0 (
    echo [Error] Model download failed. Please check network and retry.
    pause
    exit /b 1
)

:maybe_start_ollama
if /i "%~1"=="--check" goto :run_console
if exist "D:\Ollama\ollama.exe" (
    tasklist /fi "imagename eq ollama.exe" 2>nul | find /i "ollama.exe" >nul
    if errorlevel 1 (
        start "" /b "D:\Ollama\ollama.exe" serve >nul 2>&1
    )
)
if exist "%VENV_PYW%" (
    start "" "%VENV_PYW%" -X utf8 -m voice_flow.main %*
) else (
    start "" "%VENV_PY%" -X utf8 -m voice_flow.main %*
)
endlocal
exit /b 0

:run_console
"%VENV_PY%" -X utf8 -m voice_flow.main %*
set "RC=%errorlevel%"
endlocal & exit /b %RC%
