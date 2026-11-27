@echo off
setlocal
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%"

where git >nul 2>nul
if %errorlevel% neq 0 (
  echo [HonTex] Git is not installed on this PC.
  echo Download Git from https://git-scm.com/downloads or grab the latest release from GitHub.
  pause
  exit /b 1
)

if not exist ".git" (
  echo [HonTex] This folder is not a git clone.
  pause
  exit /b 1
)

echo Pulling latest HonTex updates...
git pull --ff-only
if %errorlevel% neq 0 (
  echo.
  echo [HonTex] Update paused because local tracked files were modified or network is offline.
  pause
  exit /b 1
)

echo.
echo HonTex is up to date. Restart the app if it is currently running.
pause
