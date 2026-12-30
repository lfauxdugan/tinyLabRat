@echo off
rem Compatibility shortcut for existing installations.
call "%~dp0..\Start-tinyLabRat.cmd" %*
exit /b %errorlevel%
