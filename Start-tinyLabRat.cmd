@echo off
setlocal
cd /d "%~dp0"
if not exist "tinylabrat\local.py" (
  echo Open Start-tinyLabRat.cmd from the full project folder.
  echo A launcher downloaded by itself does not include the program.
  echo.
  pause
  exit /b 1
)
rem Launch the interactive PowerShell directly in its own console.
rem Ending this wrapper immediately prevents the cmd.exe Ctrl+C Y/N prompt.
start "tinyLabRat" powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Launch-tinyLabRat.ps1" -Mode run
exit /b %errorlevel%
