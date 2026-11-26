@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
py -3.12 -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install . --timeout 180 --retries 5
if errorlevel 1 goto failed
echo Installation complete. Open the launch script to start.
pause
exit /b 0
:failed
echo Installation failed. Please read the error above.
pause
exit /b 1
