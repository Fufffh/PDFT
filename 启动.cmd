@echo off
setlocal
cd /d "%~dp0"
set NO_PROXY=localhost,127.0.0.1
set PYTHONUTF8=1
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" run.py
) else (
  echo Please run install.cmd first.
)
pause
