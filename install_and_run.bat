@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

title Antigravity Skydive v2 — Установка и запуск

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
    where py >nul 2>nul && set "PY=py -3"
)

if not defined PY (
    echo [!] Python 3.10+ не найден.
    echo Скачай Python с официального сайта:
    echo   https://www.python.org/downloads/
    echo При установке ОБЯЗАТЕЛЬНО поставь галочку "Add Python to PATH".
    echo.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [*] Создаю виртуальное окружение .venv ...
    %PY% -m venv .venv
    if errorlevel 1 (
        echo [!] Не удалось создать .venv.
        pause
        exit /b 1
    )
)

if not exist ".venv\.deps_installed" (
    echo [*] Устанавливаю зависимости ^(PySide6, faster-whisper, sounddevice...^) — это делается 1 раз...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [!] Ошибка при установке зависимостей. Проверь интернет и попробуй снова.
        pause
        exit /b 1
    )
    echo ok> ".venv\.deps_installed"
    echo [+] Готово! Запускаю Antigravity Skydive...
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" main.py %*
) else (
    ".venv\Scripts\python.exe" main.py %*
)
