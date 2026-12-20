@echo off
setlocal EnableExtensions
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto :use_venv
python main.py %*
if errorlevel 1 pause
exit /b %errorlevel%

:use_venv
".venv\Scripts\python.exe" main.py %*
if errorlevel 1 pause
exit /b %errorlevel%
