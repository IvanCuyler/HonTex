@echo off
setlocal
cd /d "%~dp0"

where git >nul 2>nul
if %errorlevel% neq 0 (
  echo [HonTex] Git is not installed on this PC.
  echo Download Git from https://git-scm.com/downloads or download the latest ZIP from the repository.
  pause
  exit /b 1
)

if not exist ".git" (
  echo [HonTex] This folder was not cloned via git, so git pull cannot run here.
  echo Clone the repository with git clone to enable 1-click updates.
  pause
  exit /b 1
)

echo Pulling latest HonTex updates (your local config, projects, API keys, and TinyTeX are untouched)...
git pull --ff-only
if %errorlevel% neq 0 (
  echo.
  echo [HonTex] Update paused because local tracked files were modified or network is offline.
  pause
  exit /b 1
)

echo.
echo HonTex is up to date! If HonTex is currently open, click its top-right power button and relaunch.
pause
