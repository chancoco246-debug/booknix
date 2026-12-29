@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
set "PY="
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul && set "PY=python"
if not defined PY py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY (
  where py >nul 2>nul
  if not errorlevel 1 (
    echo Python runtime is not installed yet. Installing Python 3.13, please wait...
    py install 3.13
    py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
  )
)
if not defined PY (
  echo Python is not installed. Download it from https://www.python.org/downloads/
  echo During setup tick "Add python.exe to PATH", then run this file again.
  pause
  exit /b
)
echo Using: %PY%
echo Installing / updating telethon...
%PY% -m pip install --quiet --disable-pip-version-check --upgrade telethon qrcode
%PY% sverka.py
pause
