@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Antigravity Skydive v2

echo ============================================
echo   Antigravity Skydive v2 - Setup ^& Launch
echo ============================================
echo.

set "PY_CMD="

py -3.12 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if %errorlevel%==0 set "PY_CMD=py -3.12"
if defined PY_CMD goto :have_py

py -3.13 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if %errorlevel%==0 set "PY_CMD=py -3.13"
if defined PY_CMD goto :have_py

py -3.11 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if %errorlevel%==0 set "PY_CMD=py -3.11"
if defined PY_CMD goto :have_py

py -3.10 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if %errorlevel%==0 set "PY_CMD=py -3.10"
if defined PY_CMD goto :have_py

py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if %errorlevel%==0 set "PY_CMD=py -3"
if defined PY_CMD goto :have_py

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if %errorlevel%==0 set "PY_CMD=python"
if defined PY_CMD goto :have_py

echo [!] Working Python 3.10+ was not found.
echo.
echo Trying to install Python 3.12 via Python Install Manager...
where py >nul 2>nul
if not %errorlevel%==0 goto :no_python
py install 3.12
if not %errorlevel%==0 goto :no_python
py -3.12 -c "import sys" >nul 2>nul
if not %errorlevel%==0 goto :no_python
set "PY_CMD=py -3.12"
goto :have_py

:no_python
echo.
echo Please install Python 3.12 from:
echo   https://www.python.org/downloads/
echo Or open cmd and run:  py install 3.12
echo (Be sure to check Add python.exe to PATH.)
echo.
pause
exit /b 1

:have_py
echo [OK] Using Python: %PY_CMD%
%PY_CMD% --version
echo.

if not exist ".venv\Scripts\python.exe" goto :make_venv
".venv\Scripts\python.exe" -c "import sys" >nul 2>nul
if %errorlevel%==0 goto :check_deps
echo [!] Existing .venv looks broken, recreating...
rmdir /s /q ".venv" >nul 2>nul

:make_venv
echo [*] Creating virtual environment .venv ...
%PY_CMD% -m venv .venv
if not %errorlevel%==0 goto :venv_fail

:check_deps
if exist ".venv\.deps_installed" goto :run_app

echo [*] Installing dependencies (first launch only, takes 1-2 min)...
echo.
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if not %errorlevel%==0 goto :pip_fail
echo ok>".venv\.deps_installed"
echo.
echo [OK] All dependencies installed!
echo.

:run_app
echo [*] Starting Antigravity Skydive v2...
echo     Keep this window open or minimize it.
echo     Hotkey: Ctrl+Shift+Space (or Ctrl+Alt+Space)
echo.
".venv\Scripts\python.exe" main.py %*
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" goto :run_fail
exit /b 0

:venv_fail
echo.
echo [!] Failed to create .venv.
pause
exit /b 1

:pip_fail
echo.
echo [!] Failed to install packages. Check the error above and internet connection.
pause
exit /b 1

:run_fail
echo.
echo [!] Antigravity Skydive exited with error code %EXIT_CODE%.
pause
exit /b %EXIT_CODE%
