@echo off
rem Run Pixie straight from this source tree (the build we are testing) - no release needed.
rem One click: the dashboard opens; press Start there. Logs: agent\pixie_agent.log
setlocal EnableExtensions
set "AGENT_DIR=%~dp0agent"
if not exist "%AGENT_DIR%\main.py" (
  echo Agent not found: "%AGENT_DIR%\main.py"
  pause
  exit /b 1
)
set "PY=%AGENT_DIR%\.buildvenv\Scripts\python.exe"
if not exist "%PY%" set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Python venv not found.
  echo Create it once from this folder:
  echo    python -m venv .buildvenv
  echo    .buildvenv\Scripts\pip install -r agent\requirements.txt
  pause
  exit /b 1
)
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
cd /d "%AGENT_DIR%"
start "Pixie (dev)" /min "%PY%" "%AGENT_DIR%\main.py" %*
endlocal
