@echo off
setlocal
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%"

set "PY_CMD="
if exist "C:\Python312\python.exe" set "PY_CMD=C:\Python312\python.exe"
if not defined PY_CMD where py >nul 2>nul && (py -3 --version >nul 2>nul && set "PY_CMD=py -3")
if not defined PY_CMD where python >nul 2>nul && set "PY_CMD=python"

if not defined PY_CMD (
  echo [HonTex] Python 3 was not found. Install Python 3.8+ from https://python.org
  pause
  exit /b 1
)

echo Starting HonTex (console mode)...
%PY_CMD% "%ROOT%\app\server.py" --app-window %*
pause
