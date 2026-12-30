@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Launch-tinyLabRat.ps1" -Mode secure
if errorlevel 1 echo Storage upgrade failed. Do not restart until resolved.
pause