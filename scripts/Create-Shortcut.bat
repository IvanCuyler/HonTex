@echo off
setlocal
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%"

set "TARGET=%ROOT%\HonTex.vbs"
set "ICON=%ROOT%\app\assets\hontex.ico,0"
if exist "%ROOT%\bin\HonTex.exe" (
  set "TARGET=%ROOT%\bin\HonTex.exe"
  set "ICON=%ROOT%\bin\HonTex.exe,0"
)

echo Creating "HonTex" shortcut...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut((Join-Path '%ROOT%' 'HonTex.lnk')); $s.TargetPath = '%TARGET%'; $s.WorkingDirectory = '%ROOT%'; $s.IconLocation = '%ICON%'; $s.Description = 'HonTex Local LaTeX Editor'; $s.Save()"

if %errorlevel% equ 0 (
  echo Done. Double-click "HonTex" to launch HonTex.
) else (
  echo Could not create shortcut.
)
pause
