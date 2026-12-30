@echo off
rem Compatibility shortcut for existing installations.
call "%~dp0..\Setup-tinyLabRat.cmd" %*
exit /b %errorlevel%
