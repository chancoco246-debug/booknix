@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Download it from https://www.python.org/downloads/
  echo During setup tick the checkbox "Add python.exe to PATH", then run this file again.
  pause
  exit /b
)
echo Installing / updating telethon...
%PY% -m pip install --quiet --disable-pip-version-check --upgrade telethon
%PY% sverka.py
