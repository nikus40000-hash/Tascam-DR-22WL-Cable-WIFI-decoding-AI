@echo off
setlocal
cd /d "%~dp0"
call :pick_python
if not defined PY (
    echo Python not found. Install Python 3.11+ and create .venv.
    pause
    exit /b 1
)
set "PYTHONPATH=%CD%\src"

rem Double-click opens the GUI. Arguments are passed to the command line.
if "%~1"=="" (
    "%PY%" -m tascam_notes gui
) else (
    if not exist "%APPDATA%\tascam-notes\config.toml" if not exist "config.toml" (
        "%PY%" -m tascam_notes init-config
    )
    "%PY%" -m tascam_notes run %*
)

set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" (
    echo.
    echo Exit code %CODE%. Logs: %LOCALAPPDATA%\tascam-notes\logs
    pause
)
exit /b %CODE%

:pick_python
rem Prefer a venv that can actually transcribe, then any project venv.
set "PY="
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import whisper" >nul 2>&1 && set "PY=.venv\Scripts\python.exe"
)
if not defined PY if exist ".venv313\Scripts\python.exe" (
    ".venv313\Scripts\python.exe" -c "import whisper" >nul 2>&1 && set "PY=.venv313\Scripts\python.exe"
)
if not defined PY if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY if exist ".venv313\Scripts\python.exe" set "PY=.venv313\Scripts\python.exe"
if not defined PY set "PY=python"
exit /b 0
