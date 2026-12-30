@echo off
setlocal
cd /d "%~dp0"
if not exist "tinylabrat\setup_wizard.py" (
  echo Open Setup-tinyLabRat.cmd from the full project folder.
  echo A launcher downloaded by itself does not include the program.
  echo.
  pause
  exit /b 1
)
title tinyLabRat setup
echo tinyLabRat will reuse compatible installed Python and packages.
echo Only missing or incompatible requirements will be downloaded.
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Launch-tinyLabRat.ps1" -Mode setup
if errorlevel 1 (
  echo.
  echo Setup did not finish. Please keep the error above visible if you need help.
  pause
)
