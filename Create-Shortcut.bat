@echo off
setlocal
cd /d "%~dp0"

set "TARGET=%~dp0HonTex.vbs"
set "ICON=%~dp0app\assets\hontex.ico,0"
if exist "%~dp0bin\HonTex.exe" (
  set "TARGET=%~dp0bin\HonTex.exe"
  set "ICON=%~dp0bin\HonTex.exe,0"
)

echo Creating "HonTex" shortcut...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut((Join-Path '%~dp0' 'HonTex.lnk')); $s.TargetPath = '%TARGET%'; $s.WorkingDirectory = '%~dp0'.TrimEnd('\'); $s.IconLocation = '%ICON%'; $s.Description = 'HonTex - Zero-Limit Local LaTeX Studio'; $s.Save()"

if %errorlevel% equ 0 (
  echo Done! Double-click "HonTex" to launch HonTex.
) else (
  echo Could not create shortcut.
)
pause
